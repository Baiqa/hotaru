"""Фаза 5 плана P0: пост-проверка синтеза (раздел 3.4 CLAUDE.md) и имя модели в результате."""

import pytest

from hotaru_worker import synthesis
from hotaru_worker.synthesis import _Sentence, _SynthesisResponse

FACTS = [
    {
        "claim_id": "c1",
        "text": "Нацбанк сохранил базовую ставку",
        "evidence": "Национальный банк принял решение сохранить базовую ставку на уровне 16,5 процента годовых",
        "type": "fact",
        "source_name": "A",
        "bucket": "confirmed",
        "numbers": [{"value": 16.5, "unit": "%", "label": "ставка", "period": None}],
    },
    {
        "claim_id": "c2",
        "text": "Решение принято в пятницу",
        "evidence": "Решение принято в пятницу",
        "type": "fact",
        "source_name": "B",
        "bucket": "unique",
        "numbers": [],
    },
]


def fake_model(monkeypatch, *responses, model="test-model"):
    calls = []
    queue = list(responses)

    def _call(client, prompt):
        calls.append(prompt)
        # Последний ответ повторяется: генерация теперь повторяется, если не осталось предложений.
        return (queue.pop(0) if len(queue) > 1 else queue[0]), model

    monkeypatch.setattr(synthesis, "_call_model", _call)
    return calls


def response(*sentences):
    return _SynthesisResponse(sentences=[_Sentence(text=t, claim_ids=ids) for t, ids in sentences])


def render(monkeypatch, *responses, **kw):
    fake_model(monkeypatch, *responses, **kw)
    return synthesis.generate_render(None, "e1", FACTS, "summary_30s")


def test_valid_text_is_returned_with_model_name(monkeypatch):
    body, claims, model = render(
        monkeypatch,
        response(("Ставка сохранена на уровне 16,5%.", ["c1"]), ("Об этом сообщили в пятницу.", ["c2"])),
        model="gemini-x",
    )
    assert body == "Ставка сохранена на уровне 16,5%.\nОб этом сообщили в пятницу."
    assert claims == [["c1"], ["c2"]]
    assert model == "gemini-x"


def test_sentence_without_claim_id_is_dropped(monkeypatch):
    body, claims, _ = render(monkeypatch, response(("Предложение без опоры.", []), ("Решение в пятницу.", ["c2"])))
    assert body == "Решение в пятницу."
    assert claims == [["c2"]]


def test_unknown_claim_id_does_not_count_as_a_citation(monkeypatch):
    assert render(monkeypatch, response(("Выдуманная ссылка.", ["no-such-claim"]))) is None


def test_only_known_claim_ids_are_kept(monkeypatch):
    _, claims, _ = render(monkeypatch, response(("Решение.", ["c2", "ghost"])))
    assert claims == [["c2"]]


def test_sentence_copying_the_original_is_dropped(monkeypatch):
    copied = "Национальный банк принял решение сохранить базовую ставку на уровне 16,5 процента годовых"
    body, _, _ = render(monkeypatch, response((copied, ["c1"]), ("Решение в пятницу.", ["c2"])))
    assert body == "Решение в пятницу."


def test_copy_of_exactly_eight_words_is_caught_seven_is_not(monkeypatch):
    eight = "Национальный банк принял решение сохранить базовую ставку на"
    seven = "Национальный банк принял решение сохранить базовую ставку"
    assert render(monkeypatch, response((eight, ["c1"]))) is None
    body, _, _ = render(monkeypatch, response((seven, ["c1"])))
    assert body == seven


def test_sentence_with_foreign_number_is_dropped_rest_is_kept(monkeypatch):
    calls = fake_model(monkeypatch, response(("Ставка составила 17%.", ["c1"]), ("Ставка составила 16,5%.", ["c1"])))
    body, claims, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s")
    assert body == "Ставка составила 16,5%." and claims == [["c1"]]
    # Отброшенное предложение показывается модели в повторной попытке.
    assert len(calls) == 2 and "Ставка составила 17%." in calls[1] and "17.0" in calls[1]


def test_retry_result_with_more_sentences_wins(monkeypatch):
    first = response(("Ставка 17%.", ["c1"]), ("Решение в пятницу.", ["c2"]))
    second = response(("Ставка 16,5%.", ["c1"]), ("Решение в пятницу.", ["c2"]))
    fake_model(monkeypatch, first, second)
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s")
    assert body == "Ставка 16,5%.\nРешение в пятницу."


def test_retry_that_is_worse_keeps_first_result(monkeypatch):
    first = response(("Ставка 17%.", ["c1"]), ("Решение в пятницу.", ["c2"]), ("Ставка 16,5%.", ["c1"]))
    second = response(("Без ссылки.", []))
    fake_model(monkeypatch, first, second)
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s")
    assert body == "Решение в пятницу.\nСтавка 16,5%."


def test_scaled_numbers_match_both_ways(monkeypatch):
    facts = [dict(FACTS[1], claim_id="c5", text="Пожар локализован на площади 1,5 тысячи квадратных метров", evidence="x", numbers=[]),
             dict(FACTS[1], claim_id="c6", text="Ущерб составил 2000000 рублей", evidence="x", numbers=[])]
    fake_model(monkeypatch, response(("Площадь пожара — 1500 кв. м.", ["c5"]), ("Ущерб — 2 млн рублей.", ["c6"])))
    body, _, _ = synthesis.generate_render(None, "e1", facts, "summary_30s")
    assert body == "Площадь пожара — 1500 кв. м.\nУщерб — 2 млн рублей."


def test_generation_retried_only_when_nothing_left(monkeypatch):
    calls = fake_model(monkeypatch, response(("Ставка 17%.", ["c1"])), response(("Ставка 16,5%.", ["c1"])))
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s")
    assert body == "Ставка 16,5%." and len(calls) == 2


def test_number_missing_after_all_retries_returns_none(monkeypatch):
    fake_model(monkeypatch, *[response(("Ставка 17%.", ["c1"]))] * synthesis.MAX_GENERATION_RETRIES)
    assert synthesis.generate_render(None, "e1", FACTS, "summary_30s") is None


def test_year_allowed_only_near_publication_or_in_facts(monkeypatch):
    fake_model(monkeypatch, response(("Решение принято в 2026 году.", ["c2"]), ("Как и в октябре 2024 года.", ["c2"])))
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s", allowed_years={2025, 2026, 2027})
    assert body == "Решение принято в 2026 году."


def test_year_range_count_is_not_a_free_pass(monkeypatch):
    fake_model(monkeypatch, *[response(("Принято около 2000 постановлений.", ["c2"]))] * synthesis.MAX_GENERATION_RETRIES)
    assert synthesis.generate_render(None, "e1", FACTS, "summary_30s", allowed_years={2026}) is None


def test_numbers_from_fact_text_are_allowed(monkeypatch):
    facts = [dict(FACTS[1], claim_id="c3", text="Взрывы на «Северный поток 1» и 2 произошли", evidence="x", numbers=[])]
    fake_model(monkeypatch, response(("Взорвались обе нитки, 1 и 2.", ["c3"])))
    body, _, _ = synthesis.generate_render(None, "e1", facts, "summary_30s")
    assert "1 и 2" in body


def test_copy_of_article_body_is_dropped(monkeypatch):
    body_text = "Верховный суд Австрии разрешил лягушкам шуметь в садовом пруду по ночам"
    fake_model(monkeypatch, response(("Верховный суд Австрии разрешил лягушкам шуметь в садовом пруду.", ["c2"]), ("Решение в пятницу.", ["c2"])))
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s", originals=[body_text])
    assert body == "Решение в пятницу."


def test_no_sentences_left_returns_none(monkeypatch):
    fake_model(monkeypatch, *[response(("Без ссылки.", []))] * synthesis.MAX_GENERATION_RETRIES)
    assert synthesis.generate_render(None, "e1", FACTS, "summary_30s") is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("погибли 1 000 человек", {1000.0}),
        ("снизилась с 522 711 до 317 052", {522711.0, 317052.0}),
        ("в 20:00 со счётом 34:33", {("pair", 20, 0), ("pair", 34, 33)}),
        ("магнитуда 4,8 и 4.8", {4.8}),
        ("34 дрона за 12 часов", {34.0, 12.0}),
        ("в 2026 году 15 человек", {2026.0, 15.0}),
    ],
)
def test_number_parsing(text, expected):
    assert synthesis._extract_numbers(text) == expected


def test_time_with_dot_in_evidence_allows_colon_time(monkeypatch):
    facts = [dict(FACTS[1], claim_id="c4", text="Пожар ликвидирован", evidence="В 16.10 пожар ликвидирован.",
                  numbers=[{"value": 16.1, "unit": None, "label": "время", "period": None}])]
    fake_model(monkeypatch, response(("Пожар потушили в 16:10.", ["c4"])))
    body, _, _ = synthesis.generate_render(None, "e1", facts, "summary_30s")
    assert body == "Пожар потушили в 16:10."


def test_number_already_in_fact_text_is_not_repeated_in_numbers_field():
    fact = dict(FACTS[1], text="Пожар ликвидирован в 16:10, работали 45 человек",
                numbers=[{"value": 16.1, "unit": None, "label": "время", "period": None},
                         {"value": 45, "unit": None, "label": "люди", "period": None},
                         {"value": 8, "unit": None, "label": "техника", "period": None}])
    shown = synthesis._format_facts([fact])
    assert "numbers: [техника=8]" in shown and "тип=fact" in shown


def test_number_formatting_drops_trailing_zero():
    assert synthesis._format_number(165.0) == "165"
    assert synthesis._format_number(16.5) == "16.5"


@pytest.mark.parametrize("raw", ['{"sentences": [{"text": "a", "claim_ids": ["c1"]}]}', '[{"text": "a", "claim_ids": ["c1"]}]', '{"text": "a", "claim_ids": ["c1"]}'])
def test_parser_accepts_all_shapes_groq_returns(raw):
    assert synthesis._parse_synthesis_json(raw).sentences[0].claim_ids == ["c1"]


def test_one_digit_score_is_a_pair(monkeypatch):
    facts = [dict(FACTS[1], claim_id="c7", text="Матч завершился со счетом 2:1", evidence="x", numbers=[])]
    fake_model(monkeypatch, *[response(("Матч закончился со счетом 1:2.", ["c7"]))] * synthesis.MAX_GENERATION_RETRIES)
    assert synthesis.generate_render(None, "e1", facts, "summary_30s") is None


def test_clean_retry_of_equal_length_wins(monkeypatch):
    first = response(("Ставка 17%.", ["c1"]), ("Решение в пятницу.", ["c2"]))
    second = response(("Ставка 16,5%.", ["c1"]))
    fake_model(monkeypatch, first, second)
    body, _, _ = synthesis.generate_render(None, "e1", FACTS, "summary_30s")
    assert body == "Ставка 16,5%."


@pytest.mark.parametrize(
    "fact_text, sentence, ok",
    [
        ("Ущерб 1,5 млн рублей", "Ущерб составил 1,5 млрд рублей.", False),
        ("Ущерб 1,5 млн рублей", "Ущерб составил 1,5 миллиона рублей.", True),
        ("SpaceX valued at $1.78tn", "Оценка SpaceX — 1,78 трлн долларов.", True),
        ("Banks lost $250bn", "Банки потеряли 250 млрд долларов.", True),
        ("Banks lost $250bn", "Банки потеряли 250 млн долларов.", False),
    ],
)
def test_multiplier_is_checked_with_the_number(monkeypatch, fact_text, sentence, ok):
    facts_ = [dict(FACTS[1], claim_id="c8", text=fact_text, evidence="x", numbers=[])]
    fake_model(monkeypatch, *[response((sentence, ["c8"]))] * synthesis.MAX_GENERATION_RETRIES)
    result = synthesis.generate_render(None, "e1", facts_, "summary_30s")
    assert (result is not None) == ok


def test_publication_time_is_shown_to_the_model():
    from datetime import datetime, timezone
    fact = dict(FACTS[1], published_at=datetime(2026, 11, 7, 19, 21, tzinfo=timezone.utc))
    assert "опубликовано=07.11 19:21 UTC" in synthesis._format_facts([fact])


def test_is_russian_allows_latin_names_but_rejects_english():
    from hotaru_worker.synthesis import _is_russian
    assert _is_russian("OpenAI приобрела стартап Odessia.")
    assert _is_russian("По данным BBC News, нефть Brent подешевела на 1%.")
    assert not _is_russian("Cricket Australia chief executive Todd Greenberg said the inquiry will not be reopened.")


def test_format_facts_shows_first_evidence_quote(monkeypatch):
    from hotaru_worker import synthesis
    monkeypatch.setattr(synthesis, "SHOW_EVIDENCE", True)
    fact = {"claim_id": "c1", "type": "fact", "bucket": "unique", "source_name": "РИА Новости",
            "published_at": None, "text": "На матч собирались пустить 500 фанатов", "numbers": [],
            "evidence": "Изначально на матч собирались допустить 500 фанатов \"Де Графсхапа\"\nвторая цитата"}
    out = synthesis._format_facts([fact])
    assert "цитата: Изначально на матч собирались допустить 500 фанатов \"Де Графсхапа\"" in out
    assert "вторая цитата" not in out
    monkeypatch.setattr(synthesis, "SHOW_EVIDENCE", False)
    assert "цитата" not in synthesis._format_facts([fact])
