"""Пост-проверка полного материала (формат full_story, план stranica-sobytiya-redizain, фаза A)."""

from datetime import datetime, timezone

from hotaru_worker import story_synthesis as ss
from hotaru_worker.story_synthesis import _Quote, _Section, _StoryResponse, _StorySentence, _TimelineItem, _Verdict, _VerifyResponse

T1 = datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)
T2 = datetime(2026, 11, 9, 15, 0, tzinfo=timezone.utc)

ARTICLES = [
    {
        "article_id": "art-bbc", "source_id": 1, "source_name": "BBC", "published_at": T2,
        "title": "Nvidia shares tumble", "lead": None,
        "body": "The revelations knocked about $250bn off Nvidia's value on Monday as its share price fell by more than 4%. "
                "US President Donald Trump has said the FBI is investigating the affair.",
    },
    {
        "article_id": "art-ria", "source_id": 2, "source_name": "РИА Новости", "published_at": T1,
        "title": "Глава Nvidia признал связь", "lead": None,
        "body": "Официальный представитель МИД КНР Го Цзякунь заявил, что утверждения о китайском шпионаже беспочвенны.",
    },
]
ORIGINALS = [ss.article_text(a) for a in ARTICLES]
YEARS = {2025, 2026, 2027}


def sentence(text, *quotes):
    return _StorySentence(text=text, quotes=[_Quote(article=a, quote=q) for a, q in quotes])


def response(sentences, title="Акции Nvidia упали после скандала", lead="Акции Nvidia подешевели более чем на 4%.",
             timeline=(), background=()):
    return _StoryResponse(
        title=title, lead=lead, sections=[_Section(heading="Что произошло", sentences=sentences)],
        timeline=list(timeline), background=list(background),
    )


GOOD_4 = sentence("Акции Nvidia подешевели более чем на 4%, компания потеряла около 250 млрд долларов.",
                  ("a1", "knocked about $250bn off Nvidia's value on Monday as its share price fell by more than 4%"))
GOOD_MFA = sentence("В МИД Китая назвали обвинения в шпионаже беспочвенными.",
                    ("a2", "утверждения о китайском шпионаже беспочвенны"))


def check(resp, event_year=2026):
    return ss.check_response(resp, ARTICLES, ORIGINALS, YEARS, event_year)


def test_good_sentences_pass_and_quotes_get_article_ids():
    r = check(response([GOOD_4, GOOD_MFA]))
    assert r["sentences_kept"] == 2 and r["rejected"] == []
    quotes = r["sections"][0]["sentences"][0]["quotes"]
    assert quotes == [{"quote": quotes[0]["quote"], "article_id": "art-bbc"}]
    assert r["title"] and r["lead"]


def test_quote_must_be_verbatim_substring():
    bad = sentence("Акции Nvidia упали на 4%.", ("a1", "share price dropped by more than 4%"))
    r = check(response([bad, GOOD_MFA]))
    assert r["sentences_kept"] == 1
    assert "дословно" in r["rejected"][0][1]


def test_whitespace_differences_in_quote_are_tolerated():
    s = sentence("В МИД Китая назвали обвинения беспочвенными.", ("a2", "утверждения  о китайском\nшпионаже беспочвенны"))
    assert check(response([s]))["sentences_kept"] == 1


def test_unknown_article_is_rejected():
    s = sentence("В МИД Китая назвали обвинения беспочвенными.", ("a9", "утверждения о китайском шпионаже беспочвенны"))
    r = check(response([s, GOOD_4]))
    assert r["sentences_kept"] == 1 and "a9" in r["rejected"][0][1]


def test_number_must_be_in_own_quotes_not_elsewhere():
    # 4% есть в статье a1, но цитата предложения про МИД его не содержит.
    s = sentence("В МИД Китая назвали обвинения беспочвенными, акции упали на 4%.",
                 ("a2", "утверждения о китайском шпионаже беспочвенны"))
    r = check(response([s, GOOD_4]))
    assert r["sentences_kept"] == 1 and "чисел" in r["rejected"][0][1]


def test_scaled_english_numbers_match_russian_text():
    # «$250bn» в цитате → «250 млрд» в тексте, но не «250 млн».
    bad = sentence("Компания потеряла около 250 млн долларов.",
                   ("a1", "knocked about $250bn off Nvidia's value on Monday as its share price fell by more than 4%"))
    r = check(response([GOOD_4, bad]))
    assert r["sentences_kept"] == 1


def test_copying_eight_words_is_rejected():
    s = sentence("Официальный представитель МИД КНР Го Цзякунь заявил, что утверждения о шпионаже ложны.",
                 ("a2", "Официальный представитель МИД КНР Го Цзякунь заявил"))
    r = check(response([s, GOOD_4]))
    assert r["sentences_kept"] == 1 and "повторяет" in r["rejected"][0][1]


def test_english_sentence_is_rejected():
    s = sentence("Nvidia shares fell by more than 4% on Monday.",
                 ("a1", "its share price fell by more than 4%"))
    assert check(response([s, GOOD_4]))["sentences_kept"] == 1


def test_title_with_number_not_in_body_is_dropped():
    r = check(response([GOOD_MFA], title="Акции Nvidia упали на 4%"))
    assert r["title"] is None


def test_background_about_recent_years_is_dropped():
    bg = ["Nvidia — американский производитель графических процессоров, основанный в 1993 году.",
          "В 2025 году компания стала самой дорогой в мире."]
    r = check(response([GOOD_4], background=bg))
    assert r["background"] == [bg[0]]
    assert "недавних" in r["rejected"][0][1]


def test_select_articles_latest_and_earliest_per_outlet_sorted_by_time():
    T0 = datetime(2026, 11, 9, 5, 0, tzinfo=timezone.utc)
    rows = [
        {"article_id": "x1", "source_id": 1, "body": None, "published_at": T2},
        {"article_id": "x2", "source_id": 1, "body": "текст", "published_at": T1},
        {"article_id": "y0", "source_id": 2, "body": "длинный текст", "published_at": T0},
        {"article_id": "y1", "source_id": 2, "body": "текст", "published_at": T1},
        {"article_id": "y2", "source_id": 2, "body": "текст", "published_at": T2},
        {"article_id": "z1", "source_id": 3, "body": None, "published_at": T2},
    ]
    # Поздние с телом от каждого издания, издание без тела — последним среди первых, затем ранние.
    assert [a["article_id"] for a in ss.select_articles(rows, limit=10)] == ["y0", "x2", "y2", "z1"]
    # При лимите 2 остаются поздние статьи изданий с полным текстом, по времени.
    assert [a["article_id"] for a in ss.select_articles(rows, limit=2)] == ["x2", "y2"]


def test_quote_with_changed_quotation_marks_and_dashes_matches():
    art = [{**ARTICLES[1], "body": "Песков заявил: «Это — внутреннее дело США»."}]
    s = sentence("Песков назвал это внутренним делом США.", ("a1", 'Песков заявил: "Это - внутреннее дело США"'))
    r = ss.check_response(response([s]), art, [ss.article_text(a) for a in art], YEARS, 2026)
    assert r["sentences_kept"] == 1


def test_length_hints_depend_on_article_volume():
    rich = [{"body": "x" * 3000}] * 3
    assert "не меньше 10" in ss.length_hints(rich)[1]
    assert ss.length_hints([{"body": "x" * 500}])[1] == "3–6"


def test_generate_story_retries_with_rejections(monkeypatch):
    bad = sentence("Акции упали на 7%.", ("a1", "its share price fell by more than 4%"))
    first = response([bad, GOOD_MFA])
    second = response([GOOD_4, GOOD_MFA])
    calls = []

    def fake(client, prompt):
        calls.append(prompt)
        return (first if len(calls) == 1 else second), "test-model"

    monkeypatch.setattr(ss, "_call_model", fake)
    approve_all(monkeypatch)
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    assert len(calls) == 2 and "проверка отклонила" in calls[1]
    assert r["sentences_kept"] == 2 and r["attempt"] == 2 and r["model"] == "test-model"


def test_generate_story_returns_none_when_too_much_dropped(monkeypatch):
    bad = sentence("Акции упали на 7%.", ("a1", "its share price fell by more than 4%"))
    monkeypatch.setattr(ss, "_call_model", lambda c, p: (response([bad, bad, GOOD_MFA]), "m"))
    approve_all(monkeypatch)
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    assert r["ok"] is False and r["rejected"]


def test_generate_story_prefers_attempt_with_valid_title(monkeypatch):
    first = response([GOOD_4, GOOD_MFA], title="Акции Nvidia упали на 7%")  # число не из текста
    second = response([GOOD_MFA], title="Китай отверг обвинения в шпионаже", lead="МИД Китая отверг обвинения.")
    answers = iter([first, second])
    monkeypatch.setattr(ss, "_call_model", lambda c, p: (next(answers), "m"))
    headlines(monkeypatch, ("Акции Nvidia упали на 7%", ""))  # и переписанный заголовок негоден
    approve_all(monkeypatch)
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    assert r["ok"] and r["attempt"] == 2


def approve_all(monkeypatch, overrides=None):
    """Проверяющий говорит «да» на всё, кроме overrides {id: (вердикт, причина)}."""
    overrides = overrides or {}
    prompts = []

    def fake(client, prompt):
        prompts.append(prompt)
        ids = [line.split(".")[0] for line in prompt.split("\n") if line[:1] in "sthl" and "." in line[:4]]
        return _VerifyResponse(items=[_Verdict(id=i, verdict=overrides.get(i, ("да", ""))[0],
                                               reason=overrides.get(i, ("", ""))[1]) for i in ids])

    monkeypatch.setattr(ss, "_call_verifier", fake)
    return prompts


# ---------------------------------------------------------------- числа словами


def test_word_numbers_russian_english_and_compound():
    assert ss.word_numbers("погибли шестеро, ранены двадцать пять человек") == {6.0, 25.0}
    assert ss.word_numbers("four women and two men; twenty-one injured") == {4.0, 2.0, 21.0}
    # «один из», «семью» (семья), порядковые — не числа для проверки.
    assert ss.word_numbers("один из раненых вернулся в семью на третий день") == set()


def test_number_word_not_in_quotes_is_rejected_and_sum_is_caught():
    quotes = [{"quote": "Six people were killed in the square"}, {"quote": "three bodies were found at the house"}]
    assert ss.foreign_numbers("Погибли шесть человек на площади.", ss.allowed_numbers_in(quotes), YEARS) == set()
    assert ss.foreign_numbers("Гибель девяти человек.", ss.allowed_numbers_in(quotes), YEARS) == {9.0}
    # Слово в тексте при цифре в цитате — то же число.
    assert ss.foreign_numbers("Пострадали шесть человек.", ss.allowed_numbers_in([{"quote": "6 injured"}]), YEARS) == set()


def test_lead_with_summed_number_word_is_dropped():
    s4 = sentence("Четверо пострадавших в критическом состоянии.", ("a1", "its share price fell by more than 4%"))
    r = check(response([s4], lead="Пострадали десять человек."))
    assert r["lead"] is None


# ---------------------------------------------------------------- хроника


def tl(text, article, quote, when=None, when_source=None):
    return _TimelineItem(text=text, article=article, quote=quote, when=when, when_source=when_source)


def test_timeline_keeps_model_order_and_time_only_from_quote():
    items = [
        tl("Акции подешевели.", "a1", "The revelations knocked about $250bn off Nvidia's value on Monday",
           when="в понедельник", when_source="on Monday"),
        tl("В МИД Китая отвергли обвинения.", "a2", "утверждения о китайском шпионаже беспочвенны",
           when="9 ноября", when_source="9 ноября"),  # в цитате даты нет
        tl("Трамп сообщил о проверке ФБР.", "a1", "the FBI is investigating the affair"),
    ]
    r = check(response([GOOD_4], timeline=items))
    assert [t["text"] for t in r["timeline"]] == [i.text for i in items]  # порядок модели
    assert [t["when"] for t in r["timeline"]] == ["в понедельник", None, None]
    assert any("время не взято из цитаты" in reason for _, reason in r["rejected"])


def test_timeline_needs_three_items():
    items = [tl("Акции подешевели.", "a1", "its share price fell by more than 4%"),
             tl("Трамп сообщил о проверке.", "a1", "the FBI is investigating the affair")]
    assert check(response([GOOD_4], timeline=items))["timeline"] == []


# ---------------------------------------------------------------- проверка смысла


def checked(sentences, **kw):
    return check(response(sentences, **kw))


def test_verdicts_drop_partial_and_unsupported_sentences_and_title():
    r = checked([GOOD_4, GOOD_MFA])
    where = ss.build_verify_prompt(r, {"art-bbc": "BBC", "art-ria": "РИА Новости"})[1]
    assert set(where) == {"s1", "s2", "t", "l"}
    ss.apply_verdicts(r, [_Verdict(id="s1", verdict="да"), _Verdict(id="s2", verdict="частично", reason="другой говорящий"),
                          _Verdict(id="t", verdict="нет", reason="не о том"), _Verdict(id="l", verdict="да")], where)
    assert [s["text"] for sec in r["sections"] for s in sec["sentences"]] == [GOOD_4.text]
    assert r["sentences_kept"] == 1 and r["semantic_dropped"] == 1
    assert r["title"] is None and r["lead"]
    assert any("другой говорящий" in reason for _, reason in r["rejected"])


def test_missing_verdict_counts_as_unsupported_but_low_coverage_raises():
    r = checked([GOOD_4, GOOD_MFA])
    where = ss.build_verify_prompt(r, {})[1]
    ss.apply_verdicts(r, [_Verdict(id="s1", verdict="да"), _Verdict(id="t", verdict="да"), _Verdict(id="l", verdict="да")], where)
    assert r["sentences_kept"] == 1
    r2 = checked([GOOD_4, GOOD_MFA])
    with __import__("pytest").raises(ValueError):
        ss.apply_verdicts(r2, [_Verdict(id="s1", verdict="да")], ss.build_verify_prompt(r2, {})[1])


def test_verify_prompt_shows_source_name_per_quote():
    r = checked([GOOD_4])
    prompt = ss.build_verify_prompt(r, {"art-bbc": "BBC"})[0]
    assert "[BBC] «knocked about $250bn" in prompt and "s1." in prompt


def test_generate_story_semantic_drops_trigger_retry(monkeypatch):
    s3 = sentence("Трамп сообщил о проверке ФБР.", ("a1", "the FBI is investigating the affair"))
    monkeypatch.setattr(ss, "_call_model", lambda c, p: (response([GOOD_4, GOOD_MFA, s3]), "m"))
    prompts = approve_all(monkeypatch, {"s2": ("нет", "нет в цитате"), "s3": ("частично", "лишняя деталь")})
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    # 2 из 3 выброшено проверкой смысла → больше трети → негодно, был повтор.
    assert len(prompts) == 2 and r["ok"] is False and r["semantic_dropped"] == 2


def test_partial_with_safe_fix_replaces_text():
    s = sentence("В МИД Китая, по данным Reuters, назвали обвинения в шпионаже беспочвенными.",
                 ("a2", "утверждения о китайском шпионаже беспочвенны"))
    r = checked([GOOD_4, s])
    where = ss.build_verify_prompt(r, {})[1]
    checker = ss.make_fix_checker(ORIGINALS, YEARS)
    ss.apply_verdicts(r, [_Verdict(id="s1", verdict="да"), _Verdict(id="t", verdict="да"), _Verdict(id="l", verdict="да"),
                          _Verdict(id="s2", verdict="частично", reason="Reuters нет в цитате",
                                   fixed="В МИД Китая назвали обвинения в шпионаже беспочвенными.")], where, checker)
    texts = [x["text"] for sec in r["sections"] for x in sec["sentences"]]
    assert texts[1] == "В МИД Китая назвали обвинения в шпионаже беспочвенными."
    assert r["sentences_kept"] == 2 and r["fixed"][0]["id"] == "s2"


def test_fix_adding_new_content_or_foreign_number_is_rejected():
    s = sentence("В МИД Китая назвали обвинения беспочвенными.", ("a2", "утверждения о китайском шпионаже беспочвенны"))
    for fixed in ("Представитель министерства Го Цзякунь на брифинге в Пекине отверг обвинения как беспочвенные провокации.",
                  "В МИД Китая назвали 5 обвинений беспочвенными."):
        r = checked([GOOD_4, s])
        where = ss.build_verify_prompt(r, {})[1]
        ss.apply_verdicts(r, [_Verdict(id="s1", verdict="да"), _Verdict(id="t", verdict="да"), _Verdict(id="l", verdict="да"),
                              _Verdict(id="s2", verdict="частично", reason="r", fixed=fixed)],
                          where, ss.make_fix_checker(ORIGINALS, YEARS))
        assert r["sentences_kept"] == 1, fixed
        assert "исправление не принято" in r["rejected"][-1][1]


def test_partial_fix_of_lead_is_applied():
    r = checked([GOOD_4, GOOD_MFA], lead="Акции Nvidia подешевели более чем на 4% из-за санкций.")
    where = ss.build_verify_prompt(r, {})[1]
    ss.apply_verdicts(r, [_Verdict(id="s1", verdict="да"), _Verdict(id="s2", verdict="да"), _Verdict(id="t", verdict="да"),
                          _Verdict(id="l", verdict="частично", reason="санкций нет", fixed="Акции Nvidia подешевели более чем на 4%.")],
                      where, ss.make_fix_checker(ORIGINALS, YEARS))
    assert r["lead"] == "Акции Nvidia подешевели более чем на 4%."


def test_small_number_words_are_not_checked():
    quotes = [{"quote": "найден погибший мужчина, в соседних помещениях - мужчина и женщина"}]
    assert ss.foreign_numbers("Найдены тела двух мужчин и женщины.", ss.allowed_numbers_in(quotes), YEARS) == set()
    assert ss.foreign_numbers("Найдены тела девяти человек.", ss.allowed_numbers_in(quotes), YEARS) == {9.0}


def test_numbers_inside_names_from_articles_are_allowed():
    assert ss.name_numbers(["Сбой Microsoft 365 и винтовки AR-15, самолёт Су-35, в 2026 году, Nvidia 1993"]) == {365.0, 15.0, 35.0}
    arts = [{**ARTICLES[0], "body": ARTICLES[0]["body"] + " Microsoft 365 users were affected."}]
    s = sentence("Сбой Microsoft 365 затронул пользователей, акции упали более чем на 4%.",
                 ("a1", "its share price fell by more than 4%"))
    r = ss.check_response(response([s]), arts, [ss.article_text(a) for a in arts], YEARS, 2026)
    assert r["sentences_kept"] == 1


def test_english_thousands_can_be_written_in_russian():
    quotes = [{"quote": "Downdetector had 140,000 people report issues"}]
    allowed = ss.allowed_numbers_in(quotes)
    assert ss.foreign_numbers("Пожаловались 140 000 человек.", allowed, YEARS) == set()
    assert ss.foreign_numbers("Пожаловались 140 тысяч человек.", allowed, YEARS) == set()
    assert ss.foreign_numbers("Пожаловались 150 000 человек.", allowed, YEARS) != set()


def test_core_queue_skips_events_failed_twice(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from hotaru_worker import synthesize_story as run

    monkeypatch.setattr(run.db, "connect", lambda url: nullcontext())
    monkeypatch.setattr(run.db, "core_events_missing_story", lambda conn, since: ["a", "b", "c"])
    log = tmp_path / "log.jsonl"
    log.write_text('{"event_id":"a","result":{"ok":false}}\n{"event_id":"a","result":{"ok":false}}\n{"event_id":"c","error":"503"}\n{"event_id":"c","error":"503"}\n{"event_id":"b","result":{"ok":false}}\n', encoding="utf-8")
    assert run.core_queue("url", "2026-11-05", str(log)) == ["b", "c"]
    assert run.core_queue("url", "2026-11-05", str(tmp_path / "нет.jsonl")) == ["a", "b", "c"]


def test_outage_is_waited_out_on_the_same_event_but_other_errors_are_not(monkeypatch):
    import httpx
    import pytest
    from hotaru_worker import synthesize_story as run

    pauses = []
    monkeypatch.setattr(run.time, "sleep", pauses.append)
    answers = iter([httpx.ConnectError("нет связи"), httpx.ConnectError("нет связи"), "готово"])

    def flaky():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    assert run.generate_waiting_out_outage(flaky) == "готово"
    assert pauses == [run.OUTAGE_PAUSE_SECONDS] * 2

    def broken():
        raise ValueError("непригодный ответ")

    with pytest.raises(ValueError):
        run.generate_waiting_out_outage(broken)
    assert len(pauses) == 2


def test_sentence_leaning_on_dropped_one_is_dropped_too():
    # Прогон 2026-12-21: предложение про Кошту отклонено, а «Он также отметил…» осталось без автора.
    flat = [("Мерц выступил.", False), ("Кошта призвал к единству.", True), ("Он также отметил роль коалиции.", False),
            ("По его словам, это важно.", False), ("Германия участвует.", False), ("Он уехал.", False)]
    assert ss.leaning_after_drops(flat) == [2, 3]
    assert ss.leaning_after_drops([("Однако, по его словам, рано.", False)]) == []
    assert ss.leaning_after_drops([("А.", True), ("При этом она отказалась.", False)]) == [1]
    assert ss.leaning_after_drops([("А.", True), ("Онлайн-банк не работал.", False)]) == []


def test_leaning_sentence_dropped_by_code_check_and_by_verdict():
    bad = sentence("Акции подешевели на 9%.", ("a1", "the FBI is investigating the affair"))
    he = sentence("Он сообщил о проверке ФБР.", ("a1", "the FBI is investigating the affair"))
    r = checked([GOOD_4, bad, he, GOOD_MFA])
    assert [s["text"] for sec in r["sections"] for s in sec["sentences"]] == [GOOD_4.text, GOOD_MFA.text]
    assert r["sentences_total"] == 4 and r["sentences_kept"] == 2
    assert (he.text, ss.LEANING_REASON) in r["rejected"]

    r = checked([GOOD_4, GOOD_MFA, he])
    where = ss.build_verify_prompt(r, {})[1]
    ss.apply_verdicts(r, [_Verdict(id=k, verdict="нет" if k == "s2" else "да") for k in where], where)
    assert [s["text"] for sec in r["sections"] for s in sec["sentences"]] == [GOOD_4.text]
    assert r["sentences_kept"] == 1 and r["semantic_dropped"] == 2


# ---------------------------------------------------------------- заголовок и лид отдельным запросом


def headlines(monkeypatch, *answers):
    """Подменяет запрос заголовка: ответы (title, lead) по порядку, последний повторяется."""
    prompts = []

    def fake(client, prompt):
        prompts.append(prompt)
        title, lead = answers[min(len(prompts), len(answers)) - 1]
        return ss._HeadlineResponse(title=title, lead=lead)

    monkeypatch.setattr(ss, "_call_headline", fake)
    return prompts


BAD_LEAD = "Акции Nvidia подешевели впервые за 140 дней."
GOOD_LEAD = "Акции Nvidia подешевели более чем на 4%."


def test_bad_lead_is_rewritten_and_good_body_and_title_survive(monkeypatch):
    calls = []
    monkeypatch.setattr(ss, "_call_model", lambda c, p: (calls.append(p), (response([GOOD_4, GOOD_MFA], lead=BAD_LEAD), "m"))[1])
    verify = approve_all(monkeypatch)
    prompts = headlines(monkeypatch, ("Другой заголовок", GOOD_LEAD))
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    assert r["ok"] and r["verified"] and r["lead"] == GOOD_LEAD
    assert r["title"] == "Акции Nvidia упали после скандала"  # годный заголовок не трогаем
    assert r["sentences_kept"] == 2 and r["rejected"] == []
    assert len(calls) == 1 and len(prompts) == 1 and len(verify) == 1  # полного повтора нет
    assert BAD_LEAD in prompts[0] and GOOD_MFA.text in prompts[0]
    assert GOOD_LEAD in verify[0]  # новый лид прошёл и проверку смысла
    assert r["headline_rewritten"][0]["field"] == "lead"


def test_rewritten_headline_passes_same_checks_and_is_retried_with_reason(monkeypatch):
    r = checked([GOOD_4, GOOD_MFA], lead=BAD_LEAD)
    prompts = headlines(monkeypatch, ("", "Акции упали на 77%."), ("", GOOD_LEAD))
    assert ss.rewrite_headline(None, r, ORIGINALS, YEARS) == ["lead"]
    assert "77%" in prompts[1] and "числа не из основного текста" in prompts[1]
    assert r["lead"] == GOOD_LEAD

    r = checked([GOOD_4, GOOD_MFA], lead=BAD_LEAD)
    prompts = headlines(monkeypatch, ("", "Акции упали на 77%."))
    assert ss.rewrite_headline(None, r, ORIGINALS, YEARS) == []
    assert len(prompts) == ss.MAX_HEADLINE_TRIES
    assert r["lead"] is None and not ss.is_acceptable(r) and any(BAD_LEAD in t for t, _ in r["rejected"])


def test_headline_is_not_requested_for_bad_body_or_good_headline(monkeypatch):
    prompts = headlines(monkeypatch, ("Заголовок", GOOD_LEAD))
    bad = sentence("Акции подешевели на 9%.", ("a1", "the FBI is investigating the affair"))
    assert ss.rewrite_headline(None, checked([GOOD_4, bad], lead=BAD_LEAD), ORIGINALS, YEARS) == []
    assert ss.rewrite_headline(None, checked([GOOD_4, GOOD_MFA]), ORIGINALS, YEARS) == []
    assert prompts == []


def test_title_refused_by_verifier_is_rewritten_and_only_it_is_rechecked(monkeypatch):
    monkeypatch.setattr(ss, "_call_model", lambda c, p: (response([GOOD_4, GOOD_MFA]), "m"))
    answers = [{"t": "нет"}, {"s1": "нет", "s2": "нет"}]  # вторая проверка: вердикты текста не учитываются
    seen = []

    def fake(client, prompt):
        seen.append(prompt)
        over = answers[len(seen) - 1]
        return _VerifyResponse(items=[_Verdict(id=i, verdict=over.get(i, "да"), reason="r") for i in ("s1", "s2", "t", "l")])

    monkeypatch.setattr(ss, "_call_verifier", fake)
    headlines(monkeypatch, ("Акции Nvidia подешевели", ""))
    r = ss.generate_story(None, "e1", ARTICLES, ORIGINALS, YEARS, 2026)
    assert r["ok"] and r["title"] == "Акции Nvidia подешевели" and r["sentences_kept"] == 2
    assert len(seen) == 2 and r["semantic_dropped"] == 0


def test_unreadable_headline_answer_keeps_story_rejected(monkeypatch):
    def broken(client, prompt):
        raise ValueError("не JSON")

    monkeypatch.setattr(ss, "_call_headline", broken)
    r = checked([GOOD_4, GOOD_MFA], lead=BAD_LEAD)
    assert ss.rewrite_headline(None, r, ORIGINALS, YEARS) == [] and not ss.is_acceptable(r)
