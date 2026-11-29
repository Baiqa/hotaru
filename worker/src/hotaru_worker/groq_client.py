import logging
import time

import httpx

logger = logging.getLogger(__name__)

# Третий уровень fallback после Gemini MODEL/FALLBACK_MODEL (2026-11-08) —
# Gemini free-tier (500 generate_content/день) постоянно упирается в потолок,
# пользователь решил остаться на бесплатных тарифах и добавить второй
# бесплатный провайдер вместо перехода на платный Gemini. Нужна живая проверка
# по console.groq.com на момент настройки — бесплатные модели/лимиты Groq
# меняются; на ноябрь 2026 gpt-oss-120b — в бесплатном тарифе без карты.
MODEL = "openai/gpt-oss-120b"
BASE_URL = "https://api.groq.com/openai/v1/chat/completions"

# Минутный лимит токенов Groq (8000 токенов/мин, замер 2026-11-19) даёт 429 с коротким
# Retry-After (секунды). Это не дневная квота: без ожидания вызывающий код считал Groq
# мёртвым и останавливал группировку/синтез на первом же 429, хотя дневных запросов оставалось
# ~970 из 1000. Дневной лимит приходит с Retry-After в минуты/часы — его не пережидаем.
MAX_RATE_LIMIT_WAIT_SECONDS = 90
MAX_RATE_LIMIT_RETRIES = 3


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def call_json(api_key: str, prompt: str, timeout: float = 30.0) -> str:
    """Последний тир в цепочке fallback. На 429 с коротким Retry-After (минутный лимит) ждёт и
    повторяет до MAX_RATE_LIMIT_RETRIES раз; 429 с длинным Retry-After (дневной лимит) и
    остальные 4xx/5xx поднимаются как httpx.HTTPStatusError (.response.status_code), сетевой
    сбой — как httpx.TransportError. Решение "сдаваться или нет" принимает вызывающий код."""
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        resp = httpx.post(
            BASE_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "response_format": {"type": "json_object"},
            },
            timeout=timeout,
        )
        if resp.status_code == 429 and attempt < MAX_RATE_LIMIT_RETRIES:
            wait = _retry_after_seconds(resp)
            if wait is not None and wait <= MAX_RATE_LIMIT_WAIT_SECONDS:
                logger.warning(
                    "Groq 429 (минутный лимит), жду %.0fс (попытка %s/%s)", wait + 1, attempt + 1, MAX_RATE_LIMIT_RETRIES
                )
                time.sleep(wait + 1)
                continue
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]
    raise AssertionError("unreachable")
