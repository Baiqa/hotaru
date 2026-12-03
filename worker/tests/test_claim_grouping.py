"""Группировка фактов: сравнение с самым похожим членом группы, отношение updates, время в промпте."""

from datetime import datetime, timezone

from hotaru_worker import claim_grouping, db


def test_closest_member_is_chosen_by_embedding(monkeypatch):
    members = [
        {"text": "ранены 10", "embedding": [1.0, 0.0]},
        {"text": "погибли 5", "embedding": [0.0, 1.0]},
    ]
    monkeypatch.setattr(db, "claim_group_members_for_compare", lambda conn, gid: members)
    assert claim_grouping._closest_member(None, "g", [0.1, 0.9])["text"] == "погибли 5"


def test_closest_member_falls_back_to_first_without_embeddings(monkeypatch):
    members = [{"text": "первый", "embedding": None}, {"text": "второй", "embedding": None}]
    monkeypatch.setattr(db, "claim_group_members_for_compare", lambda conn, gid: members)
    assert claim_grouping._closest_member(None, "g", [1.0])["text"] == "первый"


def test_prompt_contains_sources_and_publication_times(monkeypatch):
    seen = {}

    def fake_call(client, model, prompt):
        seen["prompt"] = prompt
        return claim_grouping.Relation.UPDATES

    monkeypatch.setattr(claim_grouping, "_call_model", fake_call)
    monkeypatch.setattr(claim_grouping.quota, "gemini_dead_this_run", lambda: False)
    a = {"text": "погибли 5", "evidence": "погибли пять", "source_name": "РИА Новости",
         "published_at": datetime(2026, 11, 7, 16, 31, tzinfo=timezone.utc)}
    b = {"text": "погибли 6", "evidence": "погибли шесть", "source_name": "Интерфакс", "published_at": None}
    assert claim_grouping._classify_relation(None, a, b) is claim_grouping.Relation.UPDATES
    assert "РИА Новости, опубликовано 2026-11-07 16:31 UTC" in seen["prompt"]
    assert "Интерфакс, опубликовано время неизвестно" in seen["prompt"]


def test_group_claim_records_updates(monkeypatch):
    added = []
    monkeypatch.setattr(db, "event_claim_groups", lambda conn, eid: [{"id": "g", "centroid": [1.0, 0.0]}])
    monkeypatch.setattr(db, "claim_group_numbers_conflict", lambda conn, gid, cid: True)
    monkeypatch.setattr(claim_grouping, "_closest_member", lambda conn, gid, emb: {"text": "x", "evidence": "x"})
    monkeypatch.setattr(claim_grouping, "_classify_relation", lambda client, a, b: claim_grouping.Relation.UPDATES)
    monkeypatch.setattr(db, "add_claim_group_member", lambda conn, gid, cid, rel, sim: added.append(rel))
    monkeypatch.setattr(db, "recompute_claim_group", lambda conn, gid: None)
    claim = {"id": "c", "text": "погибли 6", "evidence": "y", "embedding": [1.0, 0.0]}
    assert claim_grouping.group_claim(None, None, claim, "e") == "updates"
    assert added == ["updates"]


def _scripted(monkeypatch, answers):
    prompts = []

    def fake_call(client, model, prompt):
        prompts.append(prompt)
        return answers[len(prompts) - 1]

    monkeypatch.setattr(claim_grouping, "_call_model", fake_call)
    monkeypatch.setattr(claim_grouping.quota, "gemini_dead_this_run", lambda: False)
    return prompts


PAIR = ({"text": "в супермаркетах нагрели до 50", "evidence": "a"}, {"text": "в службе крови нагрели до 110", "evidence": "b"})


def test_contradictions_disabled_become_different_without_second_call(monkeypatch):
    R = claim_grouping.Relation
    prompts = _scripted(monkeypatch, [R.CONTRADICTS])
    assert claim_grouping._classify_relation(None, *PAIR) is R.DIFFERENT
    assert len(prompts) == 1


def test_contradiction_is_verified_and_can_be_overturned(monkeypatch):
    monkeypatch.setattr(claim_grouping, "CONTRADICTIONS_ENABLED", True)
    R = claim_grouping.Relation
    prompts = _scripted(monkeypatch, [R.CONTRADICTS, R.DIFFERENT])
    assert claim_grouping._classify_relation(None, *PAIR) is R.DIFFERENT
    assert len(prompts) == 2 and "Проверка противоречия" in prompts[1]


def test_confirmed_contradiction_stays(monkeypatch):
    monkeypatch.setattr(claim_grouping, "CONTRADICTIONS_ENABLED", True)
    R = claim_grouping.Relation
    _scripted(monkeypatch, [R.CONTRADICTS, R.CONTRADICTS])
    assert claim_grouping._classify_relation(None, *PAIR) is R.CONTRADICTS


def test_other_answers_are_not_verified(monkeypatch):
    R = claim_grouping.Relation
    prompts = _scripted(monkeypatch, [R.UPDATES])
    assert claim_grouping._classify_relation(None, *PAIR) is R.UPDATES
    assert len(prompts) == 1
