import json
import logging
import os
import re
import time
from pathlib import Path

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel

from . import groq_client, quota

logger = logging.getLogger(__name__)

# Раздел 8 CLAUDE.md, открытый вопрос: "сильная модель на синтезе" — на практике
# 2026-11-04 выяснилось, что любая pro-модель недоступна без платного тарифа
# (gemini-2.5-pro: 404 "no longer available to new users"; gemini-3.1-pro: 429
# с limit=0 на free tier — не дневная квота, лимит буквально нулевой). Решение:
# пока работаем на той же дешёвой модели, что и extract_claims/group_claims —
# это даёт MVP-качество текста, а не затыкает весь Этап 2.4. Переход на pro —
# одна строка здесь, когда подключим платный тариф (см. память проекта).
# HOTARU_SYNTH_MODEL — для сравнения моделей (тест на 40 событиях, 2026-12-12).
MODEL = os.environ.get("HOTARU_SYNTH_MODEL", "gemini-3.1-flash-lite")
FALLBACK_MODEL = "gemini-3.1-flash-lite-preview"
# Модель видит точную цитату факта: в ней остаются уточнения и говорящий, которые извлечение
# иногда теряет («500 фанатов „Де Графсхапа“»). Слепой тест на 40 событиях 2026-12-12: тексты
# с ошибками 30% -> 20% (вместе с правилами 9–11 промпта). HOTARU_SYNTH_SHOW_EVIDENCE=0 выключает.
SHOW_EVIDENCE = os.environ.get("HOTARU_SYNTH_SHOW_EVIDENCE", "1") != "0"
EVIDENCE_SHOWN_CHARS = 400
MAX_RETRIES = 4
INITIAL_BACKOFF_SECONDS = 5
MAX_BACKOFF_SECONDS = 60

# Раздел 3.4 CLAUDE.md: "ни одно предложение не совпадает дословно с оригиналом
# длиннее 8 слов" — порог окна шингла.
SHINGLE_WINDOW = 8
# Генерация целиком отклоняется и повторяется, если число не найдено среди фактов
# (раздел 3.4, правило 2) — но не больше этого числа попыток, иначе событие просто
# пропускается в этом прогоне (не блокирует остальные события).
MAX_GENERATION_RETRIES = 2

_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_PROMPT_TEMPLATES = {
    "summary_30s": (_PROMPTS_DIR / "synthesize_summary_30s.txt").read_text(encoding="utf-8"),
    "full_breakdown": (_PROMPTS_DIR / "synthesize_full_breakdown.txt").read_text(encoding="utf-8"),
}

# Число в тексте — одно из трёх (порядок альтернатив важен):
#  1) пара через двоеточие: время «16:10» или счёт «34:33» — сравнивается целиком,
#     иначе «20:00» давало числа 20 и 0 (0 не находился в фактах — 2026-11-29);
#  2) число с разделителями тысяч «1 000», «522 711» (обычный, неразрывный, узкий пробел) —
#     раньше резалось на 1 и 0, на этом падало большинство из 57 отклонённых событий ядра;
#  3) обычное целое или десятичное «4,8» / «4.8».
_NUMBER_RE = re.compile(
    r"(?<![\d.,])(?:"
    r"(\d{1,3}):(\d{1,3})(?!\d)"  # и счёт «2:1»: раньше он разбирался как 2 и 1 по отдельности
    r"|(\d{1,3}(?:[    ]\d{3})+(?!\d)(?:[.,]\d+)?)"
    r"|(\d+(?:[.,]\d+)?)"
    r")"
)
# «В 16.10 пожар ликвидирован» — время через точку в цитате; разрешает и запись «16:10».
_DOT_TIME_RE = re.compile(r"(?<![\d.,])(\d{1,2})\.(\d{2})(?![\d.,])")
_THOUSANDS_SEP_RE = re.compile(r"[    ]")
_YEAR_IN_PERIOD_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2}|2100)(?!\d)")
# Года публикации статей события ± столько лет можно упоминать без факта («в 2026 году»).
ALLOWED_YEAR_DRIFT = 1
_WORD_RE = re.compile(r"\w+", re.UNICODE)


class _Sentence(BaseModel):
    text: str
    claim_ids: list[str]


class _SynthesisResponse(BaseModel):
    sentences: list[_Sentence]


def build_client() -> genai.Client:
    # См. embeddings.py: без явного таймаута зависший запрос к Gemini не попадает
    # ни в один except и висит часами с нулевой загрузкой CPU (случай 2026-11-03).
    return genai.Client(http_options=types.HttpOptions(timeout=60_000))


def _format_number(value: float) -> str:
    # Без этого модель эхом повторяет "165.0 миль в час" вместо "165 миль в час" —
    # она буквально копирует то, что видит в фактах (и это даже правильно по
    # правилу 2 раздела 3.4: число в тексте должно совпадать с числом в факте).
    return str(int(value)) if value == int(value) else f"{value:g}"


def _number_is_written_in(value: float, text: str) -> bool:
    """Число уже есть в тексте факта — тогда модель должна взять его оттуда, как написано.
    Пара «16:10» считается записью и 16.1: так время хранится в claim_numbers, и модель,
    видя 16.1 в numbers, писала «в 16.1» (2026-11-29)."""
    value = round(value, 2)
    for token in _extract_numbers(text):
        if token == value:
            return True
        if isinstance(token, tuple) and round(float(f"{token[1]}.{token[2]:02d}"), 2) == value:
            return True
    return False


def _format_published(value) -> str:
    """Время публикации в строке факта: без него правило «при обновлениях пиши последнее»
    модель выполнить не могла (2026-12-01)."""
    if value is None:
        return ""
    return f" опубликовано={value.strftime('%d.%m %H:%M')} UTC" if hasattr(value, "strftime") else f" опубликовано={value}"


def _short_evidence(evidence: str) -> str:
    """У группы цитаты всех членов склеены переводом строки — показываем первую, обрезанную."""
    first = evidence.split("\n")[0].strip()
    return first if len(first) <= EVIDENCE_SHOWN_CHARS else first[:EVIDENCE_SHOWN_CHARS] + "…"


def _format_facts(facts: list[dict]) -> str:
    lines = []
    for fact in facts:
        # В numbers показываем только числа, которых нет в тексте факта: остальные модель
        # берёт из текста в исходной записи (время, тысячи, запятая в дробях).
        extra = [n for n in fact["numbers"] if not _number_is_written_in(n["value"], fact["text"])]
        numbers = ", ".join(
            f"{n['label']}={_format_number(n['value'])}{n['unit'] or ''} ({n['period']})"
            if n["period"]
            else f"{n['label']}={_format_number(n['value'])}{n['unit'] or ''}"
            for n in extra
        )
        lines.append(
            f"- claim_id={fact['claim_id']} тип={fact.get('type') or 'fact'} bucket={fact['bucket']}"
            f" источник={fact['source_name']}{_format_published(fact.get('published_at'))}\n"
            f"  текст: {fact['text']}\n"
            f"  numbers: [{numbers}]"
            + (f"\n  цитата: {_short_evidence(fact.get('evidence'))}" if SHOW_EVIDENCE and fact.get("evidence") else "")
        )
    return "\n".join(lines)


def _parse_synthesis_json(raw: str) -> _SynthesisResponse:
    """Общий парсер для Gemini и Groq. Промпты синтеза просят JSON-список
    предложений буквально (нужно Groq'у, чтобы response_format=json_object не
    упал с 400 — OpenAI-совместимые API требуют слово "json" в промпте), но
    наша схема — объект {"sentences": [...]}; у Gemini это не противоречие
    (response_schema навязывает форму независимо от буквального текста
    промпта), а для Groq, у которого схемной привязки нет, нужна терпимость
    к обеим формам."""
    data = json.loads(raw)
    if isinstance(data, list):
        data = {"sentences": data}
    elif isinstance(data, dict) and "sentences" not in data and "text" in data:
        # Groq без схемной привязки иногда возвращает одно предложение вовсе
        # без обёртки — ни список, ни {"sentences": [...]} (реальный краш,
        # 2026-11-09: pydantic ValidationError "sentences: Field required").
        data = {"sentences": [data]}
    return _SynthesisResponse.model_validate(data)


def _call_model_groq(api_key: str, prompt: str) -> _SynthesisResponse:
    content = groq_client.call_json(api_key, prompt)
    return _parse_synthesis_json(content)


def _call_model_once(client: genai.Client, model: str, prompt: str) -> _SynthesisResponse:
    backoff = INITIAL_BACKOFF_SECONDS
    for attempt in range(MAX_RETRIES):
        try:
            result = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_SynthesisResponse,
                ),
            )
            return _parse_synthesis_json(result.text)
        except errors.APIError as exc:
            if quota.is_daily_quota(exc):
                raise
            transient = exc.code == 429 or exc.code >= 500
            if not transient or attempt == MAX_RETRIES - 1:
                raise
            logger.warning("Gemini API %s (%s), жду %sс (попытка %s/%s)", exc.code, model, backoff, attempt + 1, MAX_RETRIES)
            time.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
        except httpx.TransportError as exc:
            if attempt == MAX_RETRIES - 1:
                raise
            logger.warning(
                "сетевой сбой при обращении к Gemini API (%s, %s), жду %sс (попытка %s/%s)",
                model, exc, backoff, attempt + 1, MAX_RETRIES,
            )
            time.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
    raise AssertionError("unreachable")


def _call_model(client: genai.Client, prompt: str) -> tuple[_SynthesisResponse, str]:
    """Тот же урок, что в claim_grouping.py: короткий retry-бюджет на основной
    модели, затем фолбэк на вторую — сага 503 2026-10-26. Вместе с ответом
    возвращает имя модели, которая реально ответила (пишется в renders.model:
    раньше там всегда стояла константа MODEL, даже когда отвечал Groq)."""
    groq_api_key = os.environ.get("GROQ_API_KEY")

    # Живой тест 2026-11-09: без этой проверки прогон с мёртвой Gemini-квотой
    # жжёт полный retry-бюджет Gemini на КАЖДОМ событии/формате, прежде чем
    # упасть в Groq. Если уже знаем, что Gemini мёртв в этом прогоне, сразу
    # идём в Groq.
    if groq_api_key and quota.gemini_dead_this_run():
        return _call_model_groq(groq_api_key, prompt), groq_client.MODEL

    try:
        return _call_model_once(client, MODEL, prompt), MODEL
    except (errors.APIError, httpx.TransportError):
        logger.warning("основная модель %s не отвечает, пробую фолбэк %s", MODEL, FALLBACK_MODEL)
        try:
            return _call_model_once(client, FALLBACK_MODEL, prompt), FALLBACK_MODEL
        except (errors.APIError, httpx.TransportError) as exc2:
            if isinstance(exc2, errors.APIError) and exc2.code == 429:
                quota.mark_gemini_dead()
            if not groq_api_key:
                raise
            logger.warning("обе модели Gemini недоступны, пробую Groq (%s)", groq_client.MODEL)
            return _call_model_groq(groq_api_key, prompt), groq_client.MODEL


def _word_shingles(text: str, n: int) -> set[tuple[str, ...]]:
    words = tuple(w.lower() for w in _WORD_RE.findall(text))
    if len(words) < n:
        return set()
    return {words[i : i + n] for i in range(len(words) - n + 1)}


def _copies_original(sentence_text: str, evidence_shingles: set[tuple[str, ...]]) -> bool:
    if not evidence_shingles:
        return False
    return bool(_word_shingles(sentence_text, SHINGLE_WINDOW) & evidence_shingles)


def _extract_numbers(text: str) -> set:
    """Числа текста: float для обычных, ("pair", a, b) для «16:10» / «34:33»."""
    found: set = set()
    for m in _NUMBER_RE.finditer(text or ""):
        if m.group(1) is not None:
            found.add(("pair", int(m.group(1)), int(m.group(2))))
            continue
        raw = m.group(3) or m.group(4)
        try:
            found.add(round(float(_THOUSANDS_SEP_RE.sub("", raw).replace(",", ".")), 2))
        except ValueError:
            continue
    return found


def _is_year_like(value) -> bool:
    return isinstance(value, float) and value == int(value) and 1900 <= value <= 2100


def allowed_numbers_for(facts: list[dict]) -> set:
    """Числа, которые можно писать в тексте: claim_numbers, числа из текста и цитат фактов
    и годы из period. Раньше только claim_numbers — «Северный поток 1» из текста факта
    отклонял всю генерацию (2026-11-29)."""
    allowed: set = set()
    for fact in facts:
        for text in (fact["text"], fact.get("evidence") or ""):
            allowed |= _extract_numbers(text)
            for hours, minutes in _DOT_TIME_RE.findall(text):
                allowed.add(("pair", int(hours), int(minutes)))
            allowed |= _scaled_numbers(text)
        for n in fact["numbers"]:
            allowed.add(round(float(n["value"]), 2))
            for year in _YEAR_IN_PERIOD_RE.findall(n.get("period") or ""):
                allowed.add(float(year))
    return allowed


# Множители: сокращения и полные слова, русские и английские («$250bn», «$1.78tn», «2 trillion»).
# До 2026-12-01 полные слова и английские не распознавались, и «1,5 млрд» проходило при «1,5 млн».
_SCALE_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(тыс|млн|миллион|млрд|миллиард|трлн|триллион|thousand|million|mn|billion|bn|trillion|tn)"
    r"(?![a-z])",
    re.IGNORECASE,
)
_SCALES = {
    "тыс": 1e3, "thousand": 1e3,
    "млн": 1e6, "миллион": 1e6, "million": 1e6, "mn": 1e6,
    "млрд": 1e9, "миллиард": 1e9, "billion": 1e9, "bn": 1e9,
    "трлн": 1e12, "триллион": 1e12, "trillion": 1e12, "tn": 1e12,
}


def _scaled_numbers(text: str) -> set:
    """«1,5 тысячи» — это и 1.5, и 1500: модель вправе написать «1500 квадратных метров»
    (иначе предложение с главным фактом события выбрасывалось — пробный прогон 2026-11-30)."""
    return {
        round(float(value.replace(",", ".")) * _SCALES[unit.lower()], 2)
        for value, unit in _SCALE_RE.findall(text or "")
    }


def _foreign_numbers(text: str, allowed: set, allowed_years: set[int]) -> set:
    """Годы больше не пропускаются без проверки: модель писала «октябре 2024» и «около
    2000 постановлений» при событиях ноября 2026 (2026-11-29). Год можно, если он есть в
    фактах или близок к году публикации статей события. «1,5 тыс.» в тексте при 1500 в
    фактах — то же число. Число с множителем проверяется вместе с множителем: «1,5 млрд»
    не проходит при «1,5 млн» в фактах, хотя само 1,5 там есть."""
    scaled_in_text = {
        round(float(value.replace(",", ".")), 2): round(float(value.replace(",", ".")) * _SCALES[unit.lower()], 2)
        for value, unit in _SCALE_RE.findall(text or "")
    }
    bad = set()
    for n in _extract_numbers(text):
        if n in scaled_in_text:
            if scaled_in_text[n] not in allowed:
                bad.add(n)
            continue
        if n in allowed:
            continue
        if _is_year_like(n) and int(n) in allowed_years:
            continue
        bad.add(n)
    return bad


_CYR_RE = re.compile(r"[А-Яа-яЁё]")
_LAT_RE = re.compile(r"[A-Za-z]")
MIN_CYRILLIC_SHARE = 0.3


def _is_russian(text: str) -> bool:
    """Groq однажды написал сводку целиком по-английски (выборка 2026-12-12). Латиница в
    русском тексте нормальна (BBC News, OpenAI), поэтому порог мягкий: кириллицы хотя бы 30% букв."""
    cyr, lat = len(_CYR_RE.findall(text)), len(_LAT_RE.findall(text))
    return cyr + lat == 0 or cyr / (cyr + lat) >= MIN_CYRILLIC_SHARE


def generate_render(
    client: genai.Client,
    event_id: str,
    facts: list[dict],
    format: str,
    originals: list[str] | None = None,
    allowed_years: set[int] | None = None,
) -> tuple[str, list[list[str]], str] | None:
    """Раздел 3.4 CLAUDE.md: модель видит ТОЛЬКО facts (не исходные статьи).

    originals — заголовки, лиды и тела статей события: модель их не видит, они нужны
    только для проверки на дословное копирование (раньше сверялось лишь с evidence, и 7
    текстов ядра повторяли РИА на 9+ слов — 2026-11-29). allowed_years — годы, которые
    можно упоминать без факта (год публикации статей ± ALLOWED_YEAR_DRIFT).

    Предложение выбрасывается, если в нём нет известного claim_id, оно копирует оригинал
    или содержит число не из фактов. Генерация повторяется, только если не осталось ни
    одного предложения (раньше одно чужое число отклоняло весь текст). Возвращает
    (body, sentence_claims, model) либо None после MAX_GENERATION_RETRIES попыток.
    """
    # claim_id из БД приходит как uuid.UUID, модель возвращает строки — сравниваем
    # как строки, иначе `str in set[UUID]` всегда False (реальный баг, 2026-11-04).
    allowed_claim_ids = {str(fact["claim_id"]) for fact in facts}
    allowed_numbers = allowed_numbers_for(facts)
    years = set(allowed_years or ())
    original_shingles: set[tuple[str, ...]] = set()
    for fact in facts:
        original_shingles |= _word_shingles(fact["evidence"], SHINGLE_WINDOW)
    for text in originals or ():
        original_shingles |= _word_shingles(text, SHINGLE_WINDOW)

    prompt_template = _PROMPT_TEMPLATES[format]
    prompt = prompt_template.format(facts=_format_facts(facts))

    best: tuple[str, list[list[str]], str] | None = None
    best_len = 0
    for attempt in range(MAX_GENERATION_RETRIES):
        response, model_used = _call_model(client, prompt)

        kept_sentences: list[str] = []
        kept_claim_ids: list[list[str]] = []
        rejected: list[tuple[str, str]] = []  # (предложение, причина) — для повторной попытки
        for sentence in response.sentences:
            cited = [cid for cid in sentence.claim_ids if cid in allowed_claim_ids]
            if not cited:
                logger.info("событие %s: предложение без claim_id отброшено: %r", event_id, sentence.text)
                continue
            if not _is_russian(sentence.text):
                logger.info("событие %s: предложение не на русском, отброшено: %r", event_id, sentence.text)
                rejected.append((sentence.text, "написано не по-русски — пиши по-русски, латиницей только названия"))
                continue
            if _copies_original(sentence.text, original_shingles):
                logger.info("событие %s: предложение совпадает с оригиналом, отброшено: %r", event_id, sentence.text)
                rejected.append((sentence.text, "дословно повторяет формулировку источника — перескажи другими словами и в другом порядке"))
                continue
            bad_numbers = _foreign_numbers(sentence.text, allowed_numbers, years)
            if bad_numbers:
                logger.warning(
                    "событие %s: числа %s не найдены среди фактов, предложение отброшено: %r",
                    event_id, bad_numbers, sentence.text,
                )
                shown = ", ".join(sorted(str(n) for n in bad_numbers))
                rejected.append((sentence.text, f"числа {shown} нет в фактах — пиши числа только как в тексте фактов"))
                continue
            kept_sentences.append(sentence.text)
            kept_claim_ids.append(cited)

        current = ("\n".join(kept_sentences), kept_claim_ids, model_used)
        if kept_sentences and not rejected:
            # Чистая попытка без отброшенных предложений побеждает при равной длине: в ней мог
            # вернуться главный факт (ревью 2026-11-30 нашло, что раньше возвращалась первая).
            return current if len(kept_sentences) >= best_len else best
        if kept_sentences and len(kept_sentences) > best_len:
            best, best_len = current, len(kept_sentences)
        # Отброшенное предложение часто несёт главный факт события (пробный прогон 2026-11-30:
        # «пожар на 1,5 тыс. кв. м» и «финал 34:33» выпадали из-за близости к заголовку) —
        # повторяем генерацию, показав модели, что и почему отброшено. Лучший результат
        # (больше прошедших предложений) остаётся, если повтор не помог.
        if rejected:
            prompt = prompt_template.format(facts=_format_facts(facts)) + (
                "\n\nВ прошлой попытке эти предложения отклонены проверкой:\n"
                + "\n".join(f"- «{text}»: {reason}" for text, reason in rejected)
                + "\nНапиши сводку заново, сохранив эти факты, но исправив указанное."
            )
        logger.warning(
            "событие %s: пост-проверка отбросила %s предложений, осталось %s (попытка %s/%s)",
            event_id, len(rejected), len(kept_sentences), attempt + 1, MAX_GENERATION_RETRIES,
        )

    if best is None:
        logger.warning("событие %s: генерация не прошла пост-проверку после %s попыток, пропускаю", event_id, MAX_GENERATION_RETRIES)
    return best
