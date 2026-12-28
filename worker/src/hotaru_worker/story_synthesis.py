"""Полный материал о событии (формат full_story, план tmp/plans/stranica-sobytiya-redizain.md).

В отличие от summary_30s, модель читает полные тексты статей события (по одной от издания),
а не короткие факты: у половины событий ядра было всего 3 факта, и текст выходил в 3–4
предложения (замер 2026-12-16). Гарантию «каждое предложение имеет источник» теперь держит
код: у каждого предложения основного текста есть цитата, которая обязана дословно найтись
в своей статье. Числа предложения — только из его цитат. Фон из общих знаний модели (решение
пользователя 2026-12-16) живёт отдельно, в блоке «Справка», и не смешивается с основным текстом.
"""

import json
import logging
import os
import re
import time
from pathlib import Path

import httpx
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, Field

from . import quota
from .synthesis import (
    FALLBACK_MODEL,
    INITIAL_BACKOFF_SECONDS,
    MAX_BACKOFF_SECONDS,
    MAX_RETRIES,
    MODEL,
    SHINGLE_WINDOW,
    _foreign_numbers,
    _is_russian,
    _word_shingles,
    allowed_numbers_for,
)

logger = logging.getLogger(__name__)

FORMAT = "full_story"
BACKGROUND_ENABLED = os.environ.get("HOTARU_SYNTH_BACKGROUND", "1") != "0"
MAX_ARTICLES = 10
# Тело статьи обрезается: 10 статей по 5000 знаков — около 15 тыс. токенов на вход.
MAX_BODY_CHARS = 5000
MAX_GENERATION_RETRIES = 2
# Если пост-проверка выбросила больше этой доли предложений основного текста, генерация
# повторяется с перечнем ошибок (план, фаза A, п. 1).
MAX_DROPPED_SHARE = 1 / 3
MIN_TIMELINE_ITEMS = 3
STORY_CONTEXT_EVENTS = 3
# Справка не должна говорить о свежих событиях: у модели есть дата среза знаний, и о том, что
# произошло недавно, она пишет устаревшее (спор в плане). Год ≥ год события − 1 — признак свежего.
BACKGROUND_RECENT_YEARS = 1

_PROMPTS_DIR = Path(__file__).resolve().parents[3] / "prompts"
_PROMPT = (_PROMPTS_DIR / "synthesize_full_story.txt").read_text(encoding="utf-8")
_VERIFY_PROMPT = (_PROMPTS_DIR / "verify_full_story.txt").read_text(encoding="utf-8")
_HEADLINE_PROMPT = (_PROMPTS_DIR / "rewrite_headline.txt").read_text(encoding="utf-8")
# Сколько раз просить модель переписать отклонённые заголовок и лид к прошедшему тексту.
MAX_HEADLINE_TRIES = 2
# Проверка смысла (второй запрос): без неё в пробе 2026-12-16 было 8 смысловых ошибок в 6 из
# 18 материалов — модель добавляла к предложению детали, которых нет в его цитате.
VERIFY_ENABLED = os.environ.get("HOTARU_SYNTH_VERIFY", "1") != "0"
# Если проверяющий вернул вердикты меньше чем для этой доли утверждений — ответ негоден.
MIN_VERDICT_COVERAGE = 0.5
# Исправление от проверяющего принимается, только если почти не вносит новых слов: основы
# слов (первые 5 букв) исправления — из исходного утверждения и его цитат, новых не больше этого.
MAX_NEW_STEMS_IN_FIX = 2
_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")


class _Quote(BaseModel):
    article: str
    quote: str


class _StorySentence(BaseModel):
    text: str
    quotes: list[_Quote] = Field(default_factory=list)


class _Section(BaseModel):
    heading: str
    sentences: list[_StorySentence] = Field(default_factory=list)


class _TimelineItem(BaseModel):
    text: str
    article: str
    quote: str
    # Время пункта — только если оно есть в цитате (проба 2026-12-16: время публикации статьи
    # путало порядок в 5 хрониках из 10). when — по-русски для показа, when_source — то же
    # время дословно из цитаты, для проверки.
    when: str | None = None
    when_source: str | None = None


class _Verdict(BaseModel):
    id: str
    verdict: str
    reason: str = ""
    # Для «частично»: утверждение без неподтверждённой детали. Замер 2026-12-19: проверяющий
    # отклонял ~40% утверждений, половину — за мелочь; выбрасывать их — вернуть короткий текст.
    fixed: str = ""


class _VerifyResponse(BaseModel):
    items: list[_Verdict] = Field(default_factory=list)


class _HeadlineResponse(BaseModel):
    title: str = ""
    lead: str = ""


class _StoryResponse(BaseModel):
    title: str
    lead: str
    sections: list[_Section] = Field(default_factory=list)
    timeline: list[_TimelineItem] = Field(default_factory=list)
    background: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- вход


# Типографика, которую модель при цитировании меняет сама: кавычки «» → "", тире → дефис,
# неразрывный пробел (первый прогон 2026-12-16 потерял так цитаты). Буквы, регистр и знаки
# препинания не трогаем — это всё ещё точная подстрока, не нечёткое совпадение.
_TYPOGRAPHY = str.maketrans({
    "«": '"', "»": '"', "„": '"', "“": '"', "”": '"', "‟": '"',
    "‘": "'", "’": "'", "‚": "'", "`": "'",
    "—": "-", "–": "-", "‑": "-", "‒": "-", "−": "-",
    "\u00a0": " ", "\u202f": " ", "\u2009": " ",
})


def normalize(text: str) -> str:
    """Пробелы и переносы строк схлопываются, как в claim_extraction._verify_evidence."""
    return " ".join((text or "").split())


def quote_key(text: str) -> str:
    """Форма для сравнения цитаты со статьёй: пробелы и типографика (_TYPOGRAPHY), «…» = «...»."""
    return normalize((text or "").translate(_TYPOGRAPHY).replace("…", "..."))


PER_OUTLET = 2


def select_articles(rows: list[dict], limit: int = MAX_ARTICLES, per_outlet: int = PER_OUTLET) -> list[dict]:
    """До per_outlet статей от издания: самая ранняя и самая поздняя из тех, что с полным
    текстом (первый прогон 2026-12-16 брал только последнюю, и в материал о сюжете Nvidia
    не попали ни проверка ФБР, ни падение акций — только отставка). Сначала берётся по
    одной статье от каждого издания (поздняя, с полным текстом), потом вторые (ранние),
    пока не наберётся limit. Статьи без тела — только если у издания других нет.
    Возвращаются по времени публикации. rows: article_id, source_id, source_name, title,
    lead, body, published_at."""

    def ts(r):
        return r["published_at"].timestamp() if r.get("published_at") else 0

    by_outlet: dict = {}
    for r in rows:
        by_outlet.setdefault(r["source_id"], []).append(r)
    firsts, seconds = [], []
    for items in by_outlet.values():
        full = sorted((r for r in items if r.get("body")), key=lambda r: (ts(r), len(r["body"])))
        if not full:
            firsts.append(max(items, key=ts))
            continue
        firsts.append(full[-1])
        if per_outlet > 1 and len(full) > 1:
            seconds.append(full[0])
    # Издания с полным текстом и более свежие — вперёд, чтобы при лимите отпадали остальные.
    firsts.sort(key=lambda r: (r.get("body") is not None, ts(r)), reverse=True)
    seconds.sort(key=lambda r: len(r["body"]), reverse=True)
    picked = (firsts + seconds)[:limit]
    return sorted(picked, key=ts)


def article_text(article: dict) -> str:
    """Текст статьи, по которому проверяются цитаты, — ровно то, что видит модель."""
    body = (article.get("body") or "")[:MAX_BODY_CHARS]
    return "\n".join(t for t in (article.get("title"), article.get("lead"), body) if t)


def length_hints(articles: list[dict]) -> tuple[str, str]:
    """Сколько разделов и предложений просить: длина держится на объёме статей, а не на
    желании модели (у события с одной заметкой 15 предложений будут повторами)."""
    full = [a for a in articles if a.get("body")]
    chars = sum(min(len(a["body"]), MAX_BODY_CHARS) for a in full)
    if len(full) >= 3 and chars >= 6000:
        return "3–4", "не меньше 10 и не больше 16"
    if chars >= 2500:
        return "2–3", "не меньше 6 и не больше 10"
    return "1–2", "3–6"


def _format_articles(articles: list[dict]) -> str:
    parts = []
    for i, a in enumerate(articles, 1):
        published = a["published_at"].strftime("%d.%m %H:%M UTC") if a.get("published_at") else "время неизвестно"
        note = "" if a.get("body") else " (доступны только заголовок и анонс)"
        parts.append(f"[a{i}] {a['source_name']}, опубликовано {published}{note}\n{article_text(a)}")
    return "\n\n".join(parts)


def _format_story_context(context: list[dict]) -> str:
    if not context:
        return ""
    lines = "\n".join(
        f"- {c['started_at'].strftime('%d.%m') if c.get('started_at') else ''}: {normalize(c['summary'])}" for c in context
    )
    return (
        "Что было раньше в этом сюжете (наши прежние материалы — только чтобы понимать контекст; "
        "не пересказывай их и не цитируй, цитаты берутся только из статей ниже):\n" + lines + "\n\n"
    )


def build_prompt(articles: list[dict], story_context: list[dict] | None = None, background: bool = BACKGROUND_ENABLED) -> str:
    sections_hint, sentences_hint = length_hints(articles)
    timeline_hint = (
        "3–8 пунктов хроники в порядке, в котором всё происходило (не в порядке выхода статей): по пункту на "
        "каждый заметный поворот (происшествие, новые данные, заявления, решения). text — короткая фраза своими "
        "словами. У каждого пункта article и quote по тем же правилам, что у предложений. Поле when — когда это "
        "произошло, по-русски («7 ноября», «в субботу вечером», «около 15:00»), и when_source — то же время "
        "дословно из цитаты пункта («on Saturday evening», «15:00 local time»). Если в цитате времени нет — when и "
        "when_source не заполняй, время публикации статьи не подставляй. Не называй ничего «первым» и не пиши "
        "«впервые» — более ранние статьи могли не попасть в список. Если событие одномоментное и хроники нет — "
        "пустой список."
    )
    background_hint = (
        "0–4 предложения справки из твоих общих знаний для читателя, который ничего не знает о теме: что это за "
        "компания или организация, кто этот человек по роду занятий, что это за место. Только устойчивые сведения, "
        "которые не меняются годами. Нельзя: кто сейчас занимает должность или руководит, любые события последних "
        "двух лет, числа (кроме года основания), оценки и прогнозы, а также всё, что уже есть в статьях. Не уверен — "
        "не пиши. Цитат у справки нет."
        if background
        else "пустой список."
    )
    return _PROMPT.format(
        sections_hint=sections_hint,
        sentences_hint=sentences_hint,
        timeline_hint=timeline_hint,
        background_hint=background_hint,
        story_context=_format_story_context(story_context or []),
        articles=_format_articles(articles),
    )


# ---------------------------------------------------------------- числа словами

# Числа словами обходили проверку чисел: «гибель девяти человек» в лиде при 6 + 3 в цитатах
# (проба 2026-12-16). «Один» и «сто» не берём: «один из», «одна из причин», «сто» в
# составе слов дают ложные отказы. «Семью» не берём: это и число, и «семья».
_RU_NUMBER_WORDS = {
    2: "два две двух двум двумя двое двоих двоим",
    3: "три трех трёх трем трём тремя трое троих троим",
    4: "четыре четырех четырёх четырем четырём четырьмя четверо четверых четверым",
    5: "пять пяти пятью пятеро пятерых пятерым",
    6: "шесть шести шестью шестеро шестерых шестерым",
    7: "семь семи семеро семерых семерым",
    8: "восемь восьми восемью",
    9: "девять девяти девятью",
    10: "десять десяти десятью",
    11: "одиннадцать одиннадцати", 12: "двенадцать двенадцати", 13: "тринадцать тринадцати",
    14: "четырнадцать четырнадцати", 15: "пятнадцать пятнадцати", 16: "шестнадцать шестнадцати",
    17: "семнадцать семнадцати", 18: "восемнадцать восемнадцати", 19: "девятнадцать девятнадцати",
    20: "двадцать двадцати двадцатью", 30: "тридцать тридцати тридцатью", 40: "сорок сорока",
    50: "пятьдесят пятидесяти", 60: "шестьдесят шестидесяти", 70: "семьдесят семидесяти",
    80: "восемьдесят восьмидесяти", 90: "девяносто девяноста",
}
_EN_NUMBER_WORDS = {
    2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten",
    11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen",
    17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty", 30: "thirty", 40: "forty",
    50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety",
}
_WORD_TO_NUMBER = {
    w.replace("ё", "е"): n for table in (_RU_NUMBER_WORDS, _EN_NUMBER_WORDS) for n, forms in table.items() for w in forms.split()
}
_WORDS_RE = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
# «Один» сам по себе не число для проверки (см. выше), но во второй части составного — да:
# «twenty-one», «двадцать одна».
_COMPOUND_ONE = {"one", "один", "одна", "одно", "одного", "одной", "одному", "одним", "одну"}


def word_numbers(text: str) -> set[float]:
    """Числа, записанные словами (рус. и англ.), включая составные «двадцать пять», «twenty-five»."""
    words = [w.lower().replace("ё", "е") for w in _WORDS_RE.findall(text or "")]
    found: set[float] = set()
    i = 0
    while i < len(words):
        n = _WORD_TO_NUMBER.get(words[i])
        if n is None:
            i += 1
            continue
        nxt_word = words[i + 1] if i + 1 < len(words) else None
        nxt = 1 if nxt_word in _COMPOUND_ONE else _WORD_TO_NUMBER.get(nxt_word)
        if n >= 20 and n % 10 == 0 and nxt is not None and nxt < 10:
            found.add(float(n + nxt))
            i += 2
            continue
        found.add(float(n))
        i += 1
    return found


_EN_THOUSANDS_RE = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")


def allowed_numbers_in(quotes: list[dict]) -> set:
    """Числа, которые можно писать в предложении с этими цитатами: цифрами (с множителями) и словами."""
    allowed = allowed_numbers_for(_quote_facts(quotes))
    for q in quotes:
        allowed |= word_numbers(q["quote"])
        # «140,000» в английской цитате — сто сорок тысяч, а _extract_numbers читает запятую как дробную.
        allowed |= {float(m.replace(",", "")) for m in _EN_THOUSANDS_RE.findall(q["quote"])}
    return allowed


# Числа словами проверяются начиная с этого: «тела двух мужчин и женщины» при цитате «мужчина…
# мужчина и женщина», «этих двух случаев» — нормальная речь, а отклонялись (проба 2026-12-19).
# Ловить нужно было «гибель девяти», «десять пострадавших».
MIN_CHECKED_WORD_NUMBER = 4
# Число в названии: «Microsoft 365», «AR-15», «Су-35», «COVID-19». Годы сюда не попадают.
_NAME_NUMBER_RE = re.compile(r"(?:\b[A-Z][A-Za-z.]*[ \-]|\b[А-ЯЁ][А-Яа-яЁё]*-)(\d{1,4})\b(?![.,]\d|%)")


def name_numbers(texts: list[str]) -> set[float]:
    found = set()
    for t in texts:
        for raw in _NAME_NUMBER_RE.findall(t or ""):
            if not re.fullmatch(r"19\d{2}|20\d{2}", raw):
                found.add(float(raw))
    return found


def foreign_numbers(text: str, allowed: set, years: set[int]) -> set:
    """Числа текста (цифрами и словами), которых нет среди разрешённых."""
    bad = set(_foreign_numbers(text, allowed, years))
    bad |= {n for n in word_numbers(text) if n >= MIN_CHECKED_WORD_NUMBER and n not in allowed}
    return bad


# ---------------------------------------------------------------- модель


def _call_model_once(client: genai.Client, model: str, prompt: str, schema=_StoryResponse, temperature=None):
    backoff = INITIAL_BACKOFF_SECONDS
    for attempt in range(MAX_RETRIES):
        try:
            result = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                    temperature=temperature,
                ),
            )
            return schema.model_validate(json.loads(result.text))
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
            logger.warning("сетевой сбой Gemini (%s, %s), жду %sс", model, exc, backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
    raise AssertionError("unreachable")


def _call_model(client: genai.Client, prompt: str, schema=_StoryResponse, temperature=None):
    """Без Groq: у него короткое окно контекста, а здесь на входе полные статьи."""
    try:
        return _call_model_once(client, MODEL, prompt, schema, temperature), MODEL
    except (errors.APIError, httpx.TransportError) as exc:
        if isinstance(exc, errors.APIError) and quota.is_daily_quota(exc):
            raise
        logger.warning("основная модель %s не отвечает, пробую фолбэк %s", MODEL, FALLBACK_MODEL)
        return _call_model_once(client, FALLBACK_MODEL, prompt, schema, temperature), FALLBACK_MODEL


def _call_verifier(client: genai.Client, prompt: str) -> _VerifyResponse:
    """Отдельная точка вызова — чтобы тесты подменяли проверяющего независимо от генерации."""
    response, _ = _call_model(client, prompt, schema=_VerifyResponse, temperature=0)
    return response


def _call_headline(client: genai.Client, prompt: str) -> _HeadlineResponse:
    """Отдельная точка вызова — как у проверяющего, для подмены в тестах."""
    response, _ = _call_model(client, prompt, schema=_HeadlineResponse)
    return response


# ---------------------------------------------------------------- пост-проверка


def _check_quotes(quotes: list[_Quote], texts: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Цитаты, дословно найденные в своей статье, и причины отказа для остальных."""
    ok, bad = [], []
    for q in quotes:
        text = texts.get(q.article)
        if text is None:
            bad.append(f"статьи {q.article} нет в списке")
        elif not quote_key(q.quote) or quote_key(q.quote) not in text:
            bad.append(f"цитаты «{normalize(q.quote)}» нет в {q.article} дословно")
        else:
            ok.append({"article": q.article, "quote": normalize(q.quote)})
    return ok, bad


def _quote_facts(quotes: list[dict]) -> list[dict]:
    """Цитаты в форме фактов для allowed_numbers_for: числа цитат (с множителями «bn», «млн»)."""
    return [{"text": q["quote"], "evidence": "", "numbers": []} for q in quotes]


def _check_sentence(text: str, quotes: list[dict], shingles: set, years: set[int], extra_numbers: frozenset = frozenset()) -> str | None:
    """None — предложение прошло; иначе причина отказа (показывается модели при повторе)."""
    if not text.strip():
        return "пустое предложение"
    if not _is_russian(text):
        return "написано не по-русски — пиши по-русски, латиницей только названия"
    if _word_shingles(text, SHINGLE_WINDOW) & shingles:
        return "дословно повторяет статью — перескажи своими словами"
    bad = foreign_numbers(text, allowed_numbers_in(quotes) | extra_numbers, years)
    if bad:
        shown = ", ".join(sorted(str(n) for n in bad))
        return f"чисел {shown} нет в цитатах этого предложения — добавь цитату с ними или убери числа"
    return None


def _check_background(text: str, shingles: set, event_year: int | None) -> str | None:
    if not text.strip():
        return "пустое предложение"
    if not _is_russian(text):
        return "справка не по-русски"
    if _word_shingles(text, SHINGLE_WINDOW) & shingles:
        return "справка повторяет статью"
    if event_year:
        recent = [y for y in map(int, _YEAR_RE.findall(text)) if y >= event_year - BACKGROUND_RECENT_YEARS]
        if recent:
            return f"справка говорит о недавних годах ({', '.join(map(str, recent))}) — в справке только устойчивые сведения"
    return None


def _check_headline(value: str, shingles: set, allowed: set, years: set[int]) -> str | None:
    """Проверка заголовка или лида: числа — только из цитат прошедших предложений (allowed)."""
    if not value:
        return "пусто"
    if not _is_russian(value):
        return "не по-русски"
    if _word_shingles(value, SHINGLE_WINDOW) & shingles:
        return "дословно повторяет статью"
    if foreign_numbers(value, allowed, years):
        return "числа не из основного текста"
    return None


# Предложение, которое держится на предыдущем: «Он также отметил», «По его словам», «Это решение».
_LEANING_RE = re.compile(
    r"^(?:(?:при этом|также|кроме того|однако|ранее|позже|позднее|затем|вместе с тем|в то же время)[,\s]+)*"
    r"(?:(?:по|со)\s+(?:его|её|ее|их)\s|(?:он|она|они|оно|его|её|ее|их|ему|ей|им|это|этот|эта|эти)\b)",
    re.IGNORECASE,
)
LEANING_REASON = (
    "начинается с местоимения, а предложение, к которому оно относится, отклонено — назови человека или предмет прямо"
)


def leaning_after_drops(flat: list[tuple[str, bool]]) -> list[int]:
    """Номера предложений, потерявших опору: начинаются с местоимения, а стоявшее перед ними выброшено
    («Он также отметил…» приписывалось бы не тому человеку — прогон 2026-12-21, саммит ЕС).
    flat — весь текст по порядку: (предложение, выброшено ли)."""
    leaning, previous_dropped = [], False
    for i, (text, dropped) in enumerate(flat):
        if not dropped and previous_dropped and _LEANING_RE.search(text.strip()):
            leaning.append(i)
            dropped = True
        previous_dropped = dropped
    return leaning


def check_response(
    response: _StoryResponse,
    articles: list[dict],
    originals: list[str],
    years: set[int],
    event_year: int | None,
) -> dict:
    """Пост-проверка всего ответа. Возвращает результат с отфильтрованным содержимым,
    счётчиками и списком отказов (для повторной генерации)."""
    texts = {f"a{i}": quote_key(article_text(a)) for i, a in enumerate(articles, 1)}
    shingles: set = set()
    for t in originals:
        shingles |= _word_shingles(t, SHINGLE_WINDOW)
    names = frozenset(name_numbers(originals))
    rejected: list[tuple[str, str]] = []

    checked = []  # (предложение, цитаты, причина отказа) по порядку текста
    for section in response.sections:
        for s in section.sentences:
            quotes, bad_quotes = _check_quotes(s.quotes, texts)
            if not quotes:
                reason = "; ".join(bad_quotes) or "нет цитат"
            else:
                reason = _check_sentence(s.text, quotes, shingles, years, names)
            checked.append((s.text, quotes, reason))
    for i in leaning_after_drops([(text, bool(reason)) for text, _, reason in checked]):
        checked[i] = (*checked[i][:2], LEANING_REASON)

    sections, kept_numbers_facts, total, kept = [], [], 0, 0
    for section in response.sections:
        out = []
        for _ in section.sentences:
            text, quotes, reason = checked[total]
            total += 1
            if reason:
                rejected.append((text, reason))
                continue
            out.append({"text": text.strip(), "quotes": quotes})
            kept_numbers_facts += quotes
            kept += 1
        if out:
            sections.append({"heading": section.heading.strip(), "sentences": out})

    # Заголовок и лид — только числа из прошедших предложений основного текста.
    body_allowed = allowed_numbers_in(kept_numbers_facts) | names
    title, lead = response.title.strip(), response.lead.strip()
    for label, value in (("заголовок", title), ("лид", lead)):
        reason = _check_headline(value, shingles, body_allowed, years)
        if reason:
            rejected.append((f"{label}: {value}", reason))
            if label == "заголовок":
                title = None
            else:
                lead = None

    timeline = []
    for item in response.timeline:
        quotes, bad_quotes = _check_quotes([_Quote(article=item.article, quote=item.quote)], texts)
        reason = "; ".join(bad_quotes) if not quotes else _check_sentence(item.text, quotes, shingles, years, names)
        if reason:
            rejected.append((f"хроника: {item.text}", reason))
            continue
        when = (item.when or "").strip() or None
        if when:
            when_reason = None
            source = quote_key(item.when_source or "")
            if not source or source not in quote_key(quotes[0]["quote"]):
                when_reason = "время не взято из цитаты пункта (when_source должно быть фрагментом цитаты)"
            elif not _is_russian(when):
                when_reason = "время не по-русски"
            elif foreign_numbers(when, allowed_numbers_in([{"quote": item.when_source}]), years):
                when_reason = "числа во времени не из цитаты"
            if when_reason:
                # Пункт остаётся, но без времени: время — единственное, что в нём не подтвердилось.
                rejected.append((f"время пункта хроники: {when}", when_reason))
                when = None
        article = articles[int(item.article[1:]) - 1]
        timeline.append({
            "text": item.text.strip(),
            "when": when,
            "article_id": str(article["article_id"]),
            "quote": quotes[0]["quote"],
        })
    # Хроника из двух пунктов — не хроника. Порядок — как у модели (по ходу событий).
    if len(timeline) < MIN_TIMELINE_ITEMS:
        timeline = []

    background = []
    for text in response.background:
        reason = _check_background(text, shingles, event_year)
        if reason:
            rejected.append((f"справка: {text}", reason))
            continue
        background.append(text.strip())

    for section in sections:
        for s in section["sentences"]:
            for q in s["quotes"]:
                q["article_id"] = str(articles[int(q.pop("article")[1:]) - 1]["article_id"])

    return {
        "title": title,
        "lead": lead,
        "sections": sections,
        "timeline": timeline,
        "background": background,
        "sentences_total": total,
        "sentences_kept": kept,
        "rejected": rejected,
    }


# ---------------------------------------------------------------- проверка смысла


def _format_quotes(quotes: list[dict], source_names: dict[str, str]) -> str:
    return "\n".join(f"    — [{source_names.get(q['article_id'], '?')}] «{q['quote']}»" for q in quotes)


def build_verify_prompt(result: dict, source_names: dict[str, str]) -> tuple[str, dict[str, tuple]]:
    """Список утверждений для проверяющего и карта id → где оно лежит в result."""
    blocks, where = [], {}
    all_quotes = []
    n = 0
    for si, section in enumerate(result["sections"]):
        for ji, sentence in enumerate(section["sentences"]):
            n += 1
            sid = f"s{n}"
            where[sid] = ("sentence", si, ji)
            all_quotes += sentence["quotes"]
            blocks.append(f"{sid}. {sentence['text']}\n  цитаты:\n{_format_quotes(sentence['quotes'], source_names)}")
    for key, label in (("title", "заголовок"), ("lead", "лид")):
        if result.get(key):
            where[key[0]] = (key,)
            blocks.append(f"{key[0]}. ({label}) {result[key]}\n  цитаты: все цитаты материала (s1–s{n})")
    for ti, item in enumerate(result["timeline"]):
        tid = f"h{ti + 1}"
        where[tid] = ("timeline", ti)
        when = f" Когда: {item['when']}." if item.get("when") else ""
        blocks.append(f"{tid}. (хроника) {item['text']}{when}\n  цитаты:\n{_format_quotes([item], source_names)}")
    return _VERIFY_PROMPT.format(items="\n\n".join(blocks)), where


def _stems(text: str) -> set[str]:
    return {w.lower().replace("ё", "е")[:5] for w in _WORDS_RE.findall(text or "") if len(w) > 3}


def fix_is_safe(fixed: str, original: str, quotes: list[dict]) -> bool:
    """Исправление только убирает или заменяет формулировкой цитаты, а не добавляет новое."""
    allowed = _stems(original)
    for q in quotes:
        allowed |= _stems(q["quote"])
    return bool(fixed.strip()) and len(_stems(fixed) - allowed) <= MAX_NEW_STEMS_IN_FIX


def apply_verdicts(result: dict, verdicts: list[_Verdict], where: dict[str, tuple], check_fixed=None) -> None:
    """Применяет вердикты проверяющего: «да» — оставить; «частично» с годным исправлением —
    заменить текст исправлением; иначе («нет», «частично» без годного исправления, нет вердикта) —
    убрать (заголовок и лид — обнулить). check_fixed(kind, text, quotes) -> причина отказа или None —
    те же проверки кода, что у исходного текста (числа, язык, копирование)."""
    by_id = {v.id.strip(): v for v in verdicts}
    covered = sum(1 for k in where if k in by_id)
    if where and covered < len(where) * MIN_VERDICT_COVERAGE:
        raise ValueError(f"проверяющий вернул вердикты для {covered} из {len(where)} утверждений")

    all_quotes = [q for sec in result["sections"] for s in sec["sentences"] for q in s["quotes"]]
    drop_sentences, drop_timeline = set(), set()
    result.setdefault("fixed", [])
    for key, place in where.items():
        v = by_id.get(key)
        verdict = v.verdict.strip().lower() if v else "нет вердикта"
        if verdict == "да":
            continue
        if place[0] == "sentence":
            item = result["sections"][place[1]]["sentences"][place[2]]
            original, quotes, kind = item["text"], item["quotes"], "sentence"
        elif place[0] == "timeline":
            item = result["timeline"][place[1]]
            original, quotes, kind = item["text"], [item], "timeline"
        else:
            item, original, quotes, kind = None, result[place[0]], all_quotes, place[0]
        reason = f"проверка смысла: {verdict} — {v.reason.strip() if v and v.reason else 'вердикта нет'}"

        fixed = (v.fixed or "").strip() if v and verdict == "частично" else ""
        if fixed:
            why_not = None if fix_is_safe(fixed, original, quotes) else "исправление добавляет новое"
            if why_not is None and check_fixed is not None:
                why_not = check_fixed(kind, fixed, quotes)
            if why_not is None:
                if item is None:
                    result[place[0]] = fixed
                else:
                    item["text"] = fixed
                result["fixed"].append({"id": key, "from": original, "to": fixed, "reason": reason})
                continue
            reason += f"; исправление не принято ({why_not})"

        if place[0] == "sentence":
            drop_sentences.add((place[1], place[2]))
            result["rejected"].append((original, reason))
        elif place[0] == "timeline":
            drop_timeline.add(place[1])
            result["rejected"].append((f"хроника: {original}", reason))
        else:
            label = "заголовок" if place[0] == "title" else "лид"
            result["rejected"].append((f"{label}: {original}", reason))
            result[place[0]] = None

    flat = [((si, ji), s["text"]) for si, sec in enumerate(result["sections"]) for ji, s in enumerate(sec["sentences"])]
    for i in leaning_after_drops([(text, place in drop_sentences) for place, text in flat]):
        drop_sentences.add(flat[i][0])
        result["rejected"].append((flat[i][1], LEANING_REASON))

    sections = []
    for si, section in enumerate(result["sections"]):
        kept = [s for ji, s in enumerate(section["sentences"]) if (si, ji) not in drop_sentences]
        if kept:
            sections.append({**section, "sentences": kept})
    result["sections"] = sections
    result["sentences_kept"] -= len(drop_sentences)
    result["semantic_dropped"] = result.get("semantic_dropped", 0) + len(drop_sentences)
    timeline = [t for ti, t in enumerate(result["timeline"]) if ti not in drop_timeline]
    result["timeline"] = timeline if len(timeline) >= MIN_TIMELINE_ITEMS else []


def verify_result(client: genai.Client, result: dict, source_names: dict[str, str], check_fixed=None) -> None:
    prompt, where = build_verify_prompt(result, source_names)
    if not where:
        return
    apply_verdicts(result, _call_verifier(client, prompt).items, where, check_fixed)


def verify_headline(client: genai.Client, result: dict, source_names: dict[str, str], fields: list[str], check_fixed=None) -> None:
    """Проверка смысла только для переписанных заголовка и лида: текст уже проверен, его вердикты
    не нужны, но цитаты текста проверяющему показываются — лид сверяется с ними."""
    prompt, where = build_verify_prompt(result, source_names)
    where = {k: place for k, place in where.items() if place[0] in fields}
    if where:
        apply_verdicts(result, _call_verifier(client, prompt).items, where, check_fixed)


_HEADLINE_LABELS = {"title": "заголовок: ", "lead": "лид: "}


def missing_headline(result: dict) -> list[str]:
    """Отклонённые поля (title, lead), если сам текст годен; иначе спасать нечего."""
    if not _body_ok(result):
        return []
    return [f for f in ("title", "lead") if not result[f]]


def rewrite_headline(client: genai.Client, result: dict, originals: list[str], years: set[int]) -> list[str]:
    """Переписывает только отклонённые заголовок и/или лид по прошедшему тексту. Прогон 2026-12-21:
    у 10 событий из-за одной фразы в лиде пропадал весь годный материал. Возвращает переписанные поля."""
    fields = missing_headline(result)
    if not fields:
        return []
    shingles: set = set()
    for t in originals:
        shingles |= _word_shingles(t, SHINGLE_WINDOW)
    quotes = [q for sec in result["sections"] for s in sec["sentences"] for q in s["quotes"]]
    allowed = allowed_numbers_in(quotes) | name_numbers(originals)
    body = "\n\n".join(
        f"{sec['heading']}\n" + "\n".join(s["text"] for s in sec["sentences"]) for sec in result["sections"]
    )
    refused = [(t, r) for t, r in result["rejected"] if t.startswith(tuple(_HEADLINE_LABELS[f] for f in fields))]
    done = []
    for _ in range(MAX_HEADLINE_TRIES):
        rejected = "".join(f"- {t} — {r}\n" for t, r in refused)
        prompt = _HEADLINE_PROMPT.format(
            body=body, rejected=f"\nПроверка уже отклонила:\n{rejected}" if rejected else ""
        )
        try:
            answer = _call_headline(client, prompt)
        except ValueError as exc:  # неразборчивый ответ: материал остаётся негодным, как раньше
            logger.warning("заголовок и лид не переписаны: %s", exc)
            break
        for f in [f for f in fields if f not in done]:
            value = getattr(answer, f).strip()
            reason = _check_headline(value, shingles, allowed, years)
            if reason:
                refused.append((_HEADLINE_LABELS[f] + value, reason))
            else:
                result[f] = value
                done.append(f)
        if len(done) == len(fields):
            break
    if done:
        # Отказ старого варианта больше не повод переписывать весь материал заново.
        labels = tuple(_HEADLINE_LABELS[f] for f in done)
        result.setdefault("headline_rewritten", []).extend(
            {"field": f, "rejected": [list(x) for x in refused if x[0].startswith(_HEADLINE_LABELS[f])]} for f in done
        )
        result["rejected"] = [(t, r) for t, r in result["rejected"] if not t.startswith(labels)]
    return done


def make_fix_checker(originals: list[str], years: set[int]):
    """Проверки кода для исправлений проверяющего — те же, что у исходного текста."""
    shingles: set = set()
    for t in originals:
        shingles |= _word_shingles(t, SHINGLE_WINDOW)
    names = frozenset(name_numbers(originals))

    def check(kind: str, text: str, quotes: list[dict]) -> str | None:
        return _check_sentence(text, quotes, shingles, years, names)

    return check


def generate_story(
    client: genai.Client,
    event_id: str,
    articles: list[dict],
    originals: list[str],
    years: set[int],
    event_year: int | None,
    story_context: list[dict] | None = None,
) -> dict | None:
    """Генерация с пост-проверкой и одним повтором с перечнем ошибок. Возвращает лучшую попытку;
    годится ли она к публикации — в поле ok (негодная тоже возвращается: её отказы нужны для разбора)."""
    base_prompt = build_prompt(articles, story_context)
    source_names = {str(a["article_id"]): a["source_name"] for a in articles}
    fix_checker = make_fix_checker(originals, years)
    prompt = base_prompt
    best = None
    for attempt in range(MAX_GENERATION_RETRIES):
        response, model_used = _call_model(client, prompt)
        result = check_response(response, articles, originals, years, event_year)
        result["model"] = model_used
        result["attempt"] = attempt + 1
        result["semantic_dropped"] = 0
        # Проверка смысла — только для попытки, годной по коду: иначе квота уходит на текст,
        # который всё равно будет переписан.
        rewritten = rewrite_headline(client, result, originals, years)
        if VERIFY_ENABLED and is_acceptable(result):
            verify_result(client, result, source_names, fix_checker)
            result["verified"] = True
            # Заголовок или лид отклонил проверяющий: переписать один раз и проверить только их.
            if not rewritten:
                rewritten = rewrite_headline(client, result, originals, years)
                if rewritten and is_acceptable(result):
                    verify_headline(client, result, source_names, rewritten, fix_checker)
        result["ok"] = is_acceptable(result)
        # Годная попытка всегда лучше негодной; среди равных — где больше прошедших предложений
        # (проба 2026-12-16: побеждала попытка с отклонённым заголовком, и событие пропадало).
        if best is None or (result["ok"], result["sentences_kept"]) > (best["ok"], best["sentences_kept"]):
            best = result
        if result["ok"] and not result["rejected"]:
            return result
        logger.warning(
            "событие %s: отброшено %s из %s предложений, отказы: %s (попытка %s/%s)",
            event_id, result["sentences_total"] - result["sentences_kept"], result["sentences_total"],
            "; ".join(f"{t[:60]} — {r[:80]}" for t, r in result["rejected"]), attempt + 1, MAX_GENERATION_RETRIES,
        )
        prompt = base_prompt + (
            "\n\nВ прошлой попытке проверка отклонила:\n"
            + "\n".join(f"- «{t}»: {r}" for t, r in result["rejected"])
            + "\nНапиши материал заново, сохранив эти сведения, но исправив указанное."
        )
    return best


def _body_ok(result: dict) -> bool:
    dropped = result["sentences_total"] - result["sentences_kept"]
    return result["sentences_kept"] > 0 and dropped <= result["sentences_total"] * MAX_DROPPED_SHARE


def is_acceptable(result: dict) -> bool:
    """Есть заголовок, лид и предложения, и пост-проверка выбросила не больше MAX_DROPPED_SHARE."""
    return bool(_body_ok(result) and result["title"] and result["lead"])
