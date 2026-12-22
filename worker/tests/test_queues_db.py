"""Фаза 5 плана P0: очереди синтеза и фактов, триггер пересчёта события — на настоящей БД.

Каждый тест работает внутри транзакции, которая откатывается, поэтому в БД ничего не
остаётся. Тесты пропускаются, если DATABASE_URL недоступен (CI их не запускает).
Очередь возвращает и настоящие события, поэтому проверяется только положение
созданных тестом событий.
"""

import pytest

from dbfixtures import make_article, make_event, make_source  # noqa: F401
from hotaru_worker import db

pytestmark = pytest.mark.usefixtures("conn")


def queue_ids(conn, **kwargs) -> list:
    return [e["id"] for e in db.events_missing_render(conn, 10_000, **kwargs)]


def set_event(conn, event_id, **fields):
    assignments = ", ".join(f"{k} = %s" for k in fields)
    with conn.cursor() as cur:
        cur.execute(f"update events set {assignments} where id = %s", (*fields.values(), event_id))


# --- триггер пересчёта ---------------------------------------------------------


def test_trigger_counts_sources_and_last_article(conn):
    event_id = make_event(conn, sources=3, age_days=1)
    with conn.cursor() as cur:
        cur.execute(
            "select source_count, now() - last_article_at as age from events where id = %s", (event_id,)
        )
        row = cur.fetchone()
    assert row["source_count"] == 3
    assert 0.9 * 86400 < row["age"].total_seconds() < 1.1 * 86400


def test_trigger_follows_articles_moved_between_events(conn):
    first, second = make_event(conn, sources=2), make_event(conn, sources=1)
    with conn.cursor() as cur:
        cur.execute("select article_id from event_articles where event_id = %s limit 1", (first,))
        moved = cur.fetchone()["article_id"]
        cur.execute("update event_articles set event_id = %s where article_id = %s", (second, moved))
        cur.execute("select id, source_count from events where id = any(%s)", ([first, second],))
        counts = {r["id"]: r["source_count"] for r in cur.fetchall()}
    assert counts == {first: 1, second: 2}


# --- очередь синтеза -----------------------------------------------------------


def test_multi_source_event_goes_before_a_newer_single_source_event(conn):
    single = make_event(conn, sources=1, age_days=0.01)
    multi = make_event(conn, sources=2, age_days=0.5)
    ids = queue_ids(conn)
    assert ids.index(multi) < ids.index(single)


def test_among_equals_the_fresher_event_goes_first(conn):
    older, newer = make_event(conn, sources=2, age_days=1.5), make_event(conn, sources=2, age_days=0.2)
    ids = queue_ids(conn)
    assert ids.index(newer) < ids.index(older)


def test_event_older_than_three_days_is_not_in_the_queue(conn):
    assert make_event(conn, sources=2, age_days=3.5) not in queue_ids(conn)
    assert make_event(conn, sources=2, age_days=2.5) in queue_ids(conn)


def test_event_without_claims_is_not_in_the_queue(conn):
    assert make_event(conn, sources=2, claim=False) not in queue_ids(conn)


def test_event_with_a_current_render_leaves_the_queue_and_returns_when_a_source_is_added(conn):
    event_id = make_event(conn, sources=2)
    assert event_id in queue_ids(conn)
    with conn.cursor() as cur:
        cur.execute(
            "insert into renders (event_id, format, lang, body, model) values (%s, 'summary_30s', 'ru', 'текст', 'm')",
            (event_id,),
        )
    db.record_render_result(conn, event_id, ok=True)
    assert event_id not in queue_ids(conn)

    article_id = make_article(conn, make_source(conn), 0.1)
    with conn.cursor() as cur:
        cur.execute("insert into event_articles (article_id, event_id) values (%s, %s)", (article_id, event_id))
    assert event_id in queue_ids(conn)


def test_other_render_format_does_not_count(conn):
    event_id = make_event(conn, sources=2)
    with conn.cursor() as cur:
        cur.execute(
            "insert into renders (event_id, format, lang, body, model) values (%s, 'full_breakdown', 'ru', 'текст', 'm')",
            (event_id,),
        )
    assert event_id in queue_ids(conn)


def test_three_failures_postpone_the_event_for_a_day(conn):
    event_id = make_event(conn, sources=2)
    for _ in range(db.MAX_RENDER_ATTEMPTS - 1):
        db.record_render_result(conn, event_id, ok=False)
    assert event_id in queue_ids(conn)  # две неудачи — ещё в очереди
    db.record_render_result(conn, event_id, ok=False)
    assert event_id not in queue_ids(conn)  # третья — отложено
    set_event(conn, event_id, render_failed_at=None)
    # без метки времени неудачи условие «прошли сутки» не выполняется
    assert event_id not in queue_ids(conn)
    with conn.cursor() as cur:
        cur.execute("update events set render_failed_at = now() - interval '25 hours' where id = %s", (event_id,))
    assert event_id in queue_ids(conn)  # через сутки — снова


def test_success_resets_failure_counter(conn):
    event_id = make_event(conn, sources=2)
    db.record_render_result(conn, event_id, ok=False)
    db.record_render_result(conn, event_id, ok=True)
    with conn.cursor() as cur:
        cur.execute("select render_attempts, render_failed_at, rendered_source_count from events where id = %s", (event_id,))
        row = cur.fetchone()
    assert (row["render_attempts"], row["render_failed_at"], row["rendered_source_count"]) == (0, None, 2)


def test_exclude_removes_events_from_the_queue(conn):
    event_id = make_event(conn, sources=2)
    assert event_id not in queue_ids(conn, exclude=[event_id])


# --- очереди фактов ------------------------------------------------------------


def article_ids(conn, scope):
    return [a["id"] for a in db.articles_missing_claims(conn, 100_000, scope)]


def test_claims_scope_multi_takes_articles_of_fresh_multi_events_even_if_the_article_is_old(conn):
    event_id = make_event(conn, sources=2, age_days=0.1, claim=False)
    old = make_article(conn, make_source(conn), 2.9, claim=False)
    with conn.cursor() as cur:
        cur.execute("insert into event_articles (article_id, event_id) values (%s, %s)", (old, event_id))
        cur.execute("select article_id from event_articles where event_id = %s", (event_id,))
        members = [r["article_id"] for r in cur.fetchall()]
    multi, rest = article_ids(conn, "multi"), article_ids(conn, "rest")
    assert all(a in multi for a in members)
    assert not any(a in rest for a in members)


def test_claims_scope_rest_takes_single_events_and_unclustered_fresh_articles(conn):
    single = make_event(conn, sources=1, claim=False)
    with conn.cursor() as cur:
        cur.execute("select article_id from event_articles where event_id = %s", (single,))
        single_article = cur.fetchone()["article_id"]
    unclustered = make_article(conn, make_source(conn), 0.2, claim=False)
    stale = make_article(conn, make_source(conn), 5, claim=False)
    rest = article_ids(conn, "rest")
    assert single_article in rest and unclustered in rest
    assert stale not in rest and stale not in article_ids(conn, "multi") and stale not in article_ids(conn, "all")


def test_claims_queue_is_freshest_first(conn):
    older = make_article(conn, make_source(conn), 2, claim=False)
    newer = make_article(conn, make_source(conn), 0.1, claim=False)
    ids = article_ids(conn, "rest")
    assert ids.index(newer) < ids.index(older)


def test_poisoned_article_leaves_the_queue_after_three_attempts(conn):
    article_id = make_article(conn, make_source(conn), 0.1, claim=False)
    for _ in range(db.MAX_CLAIMS_ATTEMPTS - 1):
        db.bump_claims_attempts(conn, article_id)
    assert article_id in article_ids(conn, "rest")
    db.bump_claims_attempts(conn, article_id)
    assert article_id not in article_ids(conn, "rest")


def test_embeddings_and_grouping_only_for_fresh_multi_source_events(conn):
    single = make_event(conn, sources=1)
    multi = make_event(conn, sources=2)
    with conn.cursor() as cur:
        cur.execute(
            "select c.id, ea.event_id from claims c join event_articles ea on ea.article_id = c.article_id where ea.event_id = any(%s)",
            ([single, multi],),
        )
        by_event = {}
        for r in cur.fetchall():
            by_event.setdefault(r["event_id"], []).append(r["id"])
    to_embed = {c["id"] for c in db.claims_missing_embedding(conn, 100_000)}
    assert set(by_event[multi]) <= to_embed
    assert not set(by_event[single]) & to_embed


# --- окно свежести и «одна статья от издания» (разбор накопленного) -------------


def test_fresh_days_default_and_env_override(monkeypatch):
    monkeypatch.delenv("HOTARU_QUEUE_FRESH_DAYS", raising=False)
    assert db._queue_fresh_days() == 3
    monkeypatch.setenv("HOTARU_QUEUE_FRESH_DAYS", "20")
    assert db._queue_fresh_days() == 20
    monkeypatch.setenv("HOTARU_QUEUE_FRESH_DAYS", "  ")
    assert db._queue_fresh_days() == 3
    for bad in ("0", "-5", "abc", "1000", "2.5"):
        monkeypatch.setenv("HOTARU_QUEUE_FRESH_DAYS", bad)
        with pytest.raises(ValueError):
            db._queue_fresh_days()


def test_wider_fresh_window_brings_old_multi_event_into_every_queue(conn, monkeypatch):
    event_id = make_event(conn, sources=2, age_days=10, claim=False)
    with conn.cursor() as cur:
        cur.execute("select article_id from event_articles where event_id = %s", (event_id,))
        members = [r["article_id"] for r in cur.fetchall()]
    assert not any(a in article_ids(conn, "multi") for a in members)
    monkeypatch.setattr(db, "QUEUE_FRESH_DAYS", 20)
    assert all(a in article_ids(conn, "multi") for a in members)
    # событие с фактами попадает в очередь синтеза только при широком окне
    with_claims = make_event(conn, sources=2, age_days=10)
    assert with_claims in queue_ids(conn)
    monkeypatch.setattr(db, "QUEUE_FRESH_DAYS", 3)
    assert with_claims not in queue_ids(conn)


def _add_to_event(conn, article_id, event_id):
    with conn.cursor() as cur:
        cur.execute("insert into event_articles (article_id, event_id) values (%s, %s)", (article_id, event_id))


def _one_per_outlet_ids(conn):
    return {a["id"] for a in db.articles_missing_claims(conn, 100_000, "multi", one_per_outlet=True)}


def test_one_per_outlet_takes_a_single_pending_article_per_source_in_event(conn):
    event_id = make_event(conn, sources=2, claim=False)
    source = make_source(conn)
    first = make_article(conn, source, 0.2, claim=False)
    second = make_article(conn, source, 0.2, claim=False)
    _add_to_event(conn, first, event_id)
    _add_to_event(conn, second, event_id)
    ids = _one_per_outlet_ids(conn)
    assert min(first, second) in ids and max(first, second) not in ids
    # без флага берутся обе
    assert {first, second} <= {a["id"] for a in db.articles_missing_claims(conn, 100_000, "multi")}


def test_one_per_outlet_skips_article_when_outlet_already_has_facts_in_event(conn):
    event_id = make_event(conn, sources=2, claim=False)
    source = make_source(conn)
    covered = make_article(conn, source, 0.2, claim=True)
    pending = make_article(conn, source, 0.2, claim=False)
    _add_to_event(conn, covered, event_id)
    _add_to_event(conn, pending, event_id)
    assert pending not in _one_per_outlet_ids(conn)


def test_one_per_outlet_outlet_with_zero_facts_is_not_covered(conn):
    event_id = make_event(conn, sources=2, claim=False)
    source = make_source(conn)
    empty = make_article(conn, source, 0.2, claim=False)
    pending = make_article(conn, source, 0.2, claim=False)
    _add_to_event(conn, empty, event_id)
    _add_to_event(conn, pending, event_id)
    with conn.cursor() as cur:
        cur.execute("update articles set claims_extracted_at = now() where id = %s", (empty,))
    assert pending in _one_per_outlet_ids(conn)


def test_one_per_outlet_does_not_mix_events(conn):
    source = make_source(conn)
    first_event = make_event(conn, sources=2, claim=False)
    second_event = make_event(conn, sources=2, claim=False)
    a = make_article(conn, source, 0.2, claim=True)
    b = make_article(conn, source, 0.2, claim=False)
    _add_to_event(conn, a, first_event)
    _add_to_event(conn, b, second_event)
    assert b in _one_per_outlet_ids(conn)


def test_require_grouped_holds_multi_events_until_all_claims_are_grouped(conn, monkeypatch):
    multi = make_event(conn, sources=2)
    single = make_event(conn, sources=1)
    assert multi in queue_ids(conn) and single in queue_ids(conn)  # без флага — как раньше
    monkeypatch.setenv("HOTARU_SYNTH_REQUIRE_GROUPED", "1")
    ids = queue_ids(conn)
    assert multi not in ids  # факты ещё без групп
    assert single in ids  # одиночные события не группируются, их флаг не касается

    with conn.cursor() as cur:
        cur.execute(
            "select c.id, ea.event_id, a.source_id from claims c join event_articles ea on ea.article_id = c.article_id "
            "join articles a on a.id = c.article_id where ea.event_id = %s",
            (multi,),
        )
        claim_rows = cur.fetchall()
        cur.execute("insert into claim_groups (event_id, bucket) values (%s, 'unique') returning id", (multi,))
        group_id = cur.fetchone()["id"]
        grouped = claim_rows[0]["id"]
        cur.execute(
            "insert into claim_group_members (claim_group_id, claim_id, relation, similarity_score) values (%s, %s, 'confirms', 0.9)",
            (group_id, grouped),
        )
    assert multi not in queue_ids(conn)  # сгруппирован только один факт из двух
    with conn.cursor() as cur:
        cur.execute(
            "insert into claim_group_members (claim_group_id, claim_id, relation, similarity_score) values (%s, %s, 'confirms', 0.9)",
            (group_id, claim_rows[1]["id"]),
        )
    assert multi in queue_ids(conn)


def test_merge_drops_absorbed_claim_groups_so_facts_are_regrouped(conn):
    canonical = make_event(conn, sources=2)
    absorbed = make_event(conn, sources=1)
    with conn.cursor() as cur:
        cur.execute(
            "select c.id from claims c join event_articles ea on ea.article_id = c.article_id where ea.event_id = %s",
            (absorbed,),
        )
        claim_id = cur.fetchone()["id"]
        cur.execute("insert into claim_groups (event_id, bucket) values (%s, 'unique') returning id", (absorbed,))
        group_id = cur.fetchone()["id"]
        cur.execute(
            "insert into claim_group_members (claim_group_id, claim_id, relation) values (%s, %s, 'confirms')",
            (group_id, claim_id),
        )
    db.merge_events(conn, canonical, absorbed)
    with conn.cursor() as cur:
        cur.execute("select count(*) n from claim_groups where event_id = %s", (absorbed,))
        assert cur.fetchone()["n"] == 0
        cur.execute("select count(*) n from claim_group_members where claim_id = %s", (claim_id,))
        assert cur.fetchone()["n"] == 0  # факт снова без группы — встанет в очередь группировки
        cur.execute("select status, canonical_id from events where id = %s", (absorbed,))
        row = cur.fetchone()
        assert row["status"] == "merged" and row["canonical_id"] == canonical


def test_save_story_render_replaces_quotes_and_timeline(conn):
    event_id = make_event(conn, sources=1)
    article_id = str(db.event_articles_for_story(conn, event_id)[0]["article_id"])

    def result(*texts, timeline=()):
        return {
            "ok": True, "title": "Заголовок", "lead": "Лид.", "background": ["Справка."],
            "sections": [{"heading": "Раздел", "sentences": [
                {"text": t, "quotes": [{"article_id": article_id, "quote": "текст"}]} for t in texts]}],
            "timeline": [{"text": t, "when": None, "article_id": article_id, "quote": "текст"} for t in timeline],
        }

    db.save_story_render(conn, event_id, "m1", result("А.", "Б.", timeline=("х", "у", "z")))
    db.save_story_render(conn, event_id, "m2", result("В."))
    with conn.cursor() as cur:
        cur.execute("select id, body, model, title from renders where event_id = %s and format = 'full_story'", (event_id,))
        rows = cur.fetchall()
        assert len(rows) == 1 and rows[0]["model"] == "m2" and '"В."' in rows[0]["body"]
        cur.execute("select count(*) n from render_quotes where render_id = %s", (rows[0]["id"],))
        assert cur.fetchone()["n"] == 1
        cur.execute("select count(*) n from render_timeline where render_id = %s", (rows[0]["id"],))
        assert cur.fetchone()["n"] == 0
    with pytest.raises(ValueError):
        db.save_story_render(conn, event_id, "m", {**result("Г."), "ok": False})


def _story_with(conn, *event_ids) -> str:
    with conn.cursor() as cur:
        zero = "[" + ",".join(["0"] * 768) + "]"
        cur.execute("insert into stories (title, started_at) values ('сюжет', now()) returning id")
        story_id = cur.fetchone()["id"]
        for i, event_id in enumerate(event_ids, 1):
            cur.execute("update events set centroid = %s::vector where id = %s", (zero, event_id))
            cur.execute("insert into story_events (event_id, story_id, position) values (%s, %s, %s)", (event_id, story_id, i))
    return story_id


def _story_state(conn, story_id):
    with conn.cursor() as cur:
        cur.execute("select event_id from story_events where story_id = %s order by position", (story_id,))
        events = [r["event_id"] for r in cur.fetchall()]
        cur.execute("select status from stories where id = %s", (story_id,))
        return events, cur.fetchone()["status"]


def test_merge_removes_absorbed_event_from_its_story(conn):
    canonical, absorbed, other = make_event(conn), make_event(conn), make_event(conn)
    shared = _story_with(conn, canonical, absorbed)
    db.merge_events(conn, canonical, absorbed)
    assert _story_state(conn, shared) == ([canonical], "active")

    # Сюжет, где было только поглощённое событие, пустеет и скрывается.
    lonely = _story_with(conn, other)
    db.merge_events(conn, canonical, other)
    assert _story_state(conn, lonely) == ([], "merged")


def test_merge_moves_story_link_when_canonical_has_no_story(conn):
    canonical, absorbed = make_event(conn), make_event(conn)
    with conn.cursor() as cur:
        cur.execute("update events set centroid = ('[' || rtrim(repeat('0,', 768), ',') || ']')::vector where id = %s", (canonical,))
    story_id = _story_with(conn, absorbed)
    db.merge_events(conn, canonical, absorbed)
    assert _story_state(conn, story_id) == ([canonical], "active")


def test_event_originals_returns_texts_and_publication_years(conn):
    event_id = make_event(conn, sources=2)
    texts, years = db.event_originals(conn, event_id)
    assert texts.count("тест") == 2 and texts.count("текст") == 2
    from datetime import datetime, timezone
    now_year = datetime.now(timezone.utc).year
    assert {now_year - 1, now_year, now_year + 1} <= years


def test_updates_relation_is_allowed_and_does_not_make_group_disputed(conn):
    event_id = make_event(conn, sources=2)
    with conn.cursor() as cur:
        cur.execute(
            "select c.id from claims c join event_articles ea on ea.article_id = c.article_id where ea.event_id = %s",
            (event_id,),
        )
        first, second = [r["id"] for r in cur.fetchall()]
        cur.execute("insert into claim_groups (event_id, bucket) values (%s, 'unique') returning id", (event_id,))
        group_id = cur.fetchone()["id"]
        cur.execute("insert into claim_group_members (claim_group_id, claim_id, relation) values (%s, %s, 'confirms')", (group_id, first))
        cur.execute("insert into claim_group_members (claim_group_id, claim_id, relation) values (%s, %s, 'updates')", (group_id, second))
    db.recompute_claim_group(conn, group_id)
    with conn.cursor() as cur:
        cur.execute("select bucket, source_count from claim_groups where id = %s", (group_id,))
        row = cur.fetchone()
    assert row["bucket"] == "confirmed" and row["source_count"] == 2
