"""Groq-клиент: короткий 429 (минутный лимит токенов) пережидается, дневной — нет."""

import httpx
import pytest

from hotaru_worker import groq_client


def _response(status: int, headers: dict | None = None, content: str = "{}") -> httpx.Response:
    body = {"choices": [{"message": {"content": content}}]} if status == 200 else {"error": "x"}
    return httpx.Response(status, headers=headers or {}, json=body, request=httpx.Request("POST", groq_client.BASE_URL))


@pytest.fixture
def no_sleep(monkeypatch):
    waits: list[float] = []
    monkeypatch.setattr(groq_client.time, "sleep", waits.append)
    return waits


def _script(monkeypatch, responses: list[httpx.Response]) -> list[int]:
    calls: list[int] = []

    def fake_post(*args, **kwargs):
        calls.append(1)
        return responses[len(calls) - 1]

    monkeypatch.setattr(groq_client.httpx, "post", fake_post)
    return calls


def test_short_rate_limit_is_waited_out_and_retried(monkeypatch, no_sleep):
    calls = _script(monkeypatch, [_response(429, {"retry-after": "6"}), _response(200, content='{"ok":1}')])
    assert groq_client.call_json("k", "p") == '{"ok":1}'
    assert len(calls) == 2 and no_sleep == [7.0]


def test_daily_limit_with_long_retry_after_is_raised_without_waiting(monkeypatch, no_sleep):
    calls = _script(monkeypatch, [_response(429, {"retry-after": "3600"})])
    with pytest.raises(httpx.HTTPStatusError) as exc:
        groq_client.call_json("k", "p")
    assert exc.value.response.status_code == 429
    assert len(calls) == 1 and no_sleep == []


def test_429_without_retry_after_is_raised(monkeypatch, no_sleep):
    _script(monkeypatch, [_response(429)])
    with pytest.raises(httpx.HTTPStatusError):
        groq_client.call_json("k", "p")
    assert no_sleep == []


def test_gives_up_after_the_retry_budget(monkeypatch, no_sleep):
    calls = _script(monkeypatch, [_response(429, {"retry-after": "5"})] * (groq_client.MAX_RATE_LIMIT_RETRIES + 1))
    with pytest.raises(httpx.HTTPStatusError):
        groq_client.call_json("k", "p")
    assert len(calls) == groq_client.MAX_RATE_LIMIT_RETRIES + 1
    assert len(no_sleep) == groq_client.MAX_RATE_LIMIT_RETRIES


def test_other_errors_are_not_retried(monkeypatch, no_sleep):
    calls = _script(monkeypatch, [_response(500)])
    with pytest.raises(httpx.HTTPStatusError):
        groq_client.call_json("k", "p")
    assert len(calls) == 1 and no_sleep == []
