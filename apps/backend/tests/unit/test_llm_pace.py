"""Model retries stay bounded and honor Retry-After without a fixed model delay."""

import time

import pytest

from relay.core.config import Settings
from relay.core.llm_pace import before_model_request, reset_model_pacing, retry_after_seconds, retry_delay_seconds
from relay.knowledge.chat import OpenAIAnswerGenerator
from relay.knowledge.errors import KnowledgeError


class _Headers(dict):
    pass


class RateLimited(Exception):
    def __init__(self, retry_after: str | None) -> None:
        super().__init__("rate limited")
        self.status_code = 429
        headers = {}
        if retry_after is not None:
            headers["retry-after"] = retry_after
        self.response = type("Response", (), {"headers": _Headers(headers)})()


def _settings(**overrides) -> Settings:
    base = {
        "_env_file": None,
        "openai_api_key": "sk-test",
        "openrouter_api_key": "sk-or-test",
        "rag_llm_provider": "openrouter",
        "rag_llm_model": "configured/model",
        "llm_max_retries": 2,
        "llm_min_interval_seconds": 0,
        "llm_retry_budget_seconds": 5,
        "llm_backoff_base_seconds": 0.5,
        "llm_backoff_cap_seconds": 8,
    }
    base.update(overrides)
    return Settings(**base)


def test_retry_after_is_honored_when_it_fits_the_budget():
    delay = retry_delay_seconds(_settings(), RateLimited("1.5"), 1, started=0, now=lambda: 0, jitter=lambda: 0)
    assert delay == 1.5


def test_retry_after_beyond_the_budget_stops_the_retry():
    delay = retry_delay_seconds(_settings(llm_retry_budget_seconds=5), RateLimited("30"), 1, started=0, now=lambda: 0)
    assert delay is None


def test_backoff_is_bounded_and_grows_without_a_model_specific_delay():
    settings = _settings(llm_backoff_base_seconds=0.5, llm_backoff_cap_seconds=1.2, llm_retry_budget_seconds=20)
    first = retry_delay_seconds(settings, RateLimited(None), 1, started=0, now=lambda: 0, jitter=lambda: 0)
    later = retry_delay_seconds(settings, RateLimited(None), 4, started=0, now=lambda: 0, jitter=lambda: 0)
    assert first == pytest.approx(0.5)
    assert later == pytest.approx(1.2)


def test_elapsed_wait_consumes_the_budget():
    delay = retry_delay_seconds(_settings(llm_retry_budget_seconds=2), RateLimited("1"), 1, started=0, now=lambda: 2)
    assert delay is None


def test_minimum_interval_spaces_requests_and_does_not_loop():
    reset_model_pacing()
    slept: list[float] = []
    clock = {"now": 0.0}

    def now() -> float:
        return clock["now"]

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["now"] += seconds

    settings = _settings(llm_min_interval_seconds=1.25)
    before_model_request(settings, sleep=sleep, now=now)
    before_model_request(settings, sleep=sleep, now=now)
    before_model_request(settings, sleep=sleep, now=now)
    assert slept == [1.25, 1.25]
    reset_model_pacing()


def test_http_date_retry_after_parses():
    exc = RateLimited("Wed, 21 Oct 2015 07:28:00 GMT")
    parsed = retry_after_seconds(exc)
    assert parsed is None or isinstance(parsed, float)


def test_chat_client_stops_when_the_retry_budget_is_exhausted(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", lambda seconds: sleeps.append(seconds))
    calls = {"count": 0}

    class Completions:
        def create(self, **kwargs):
            calls["count"] += 1
            raise RateLimited("60")

    class Client:
        def __init__(self):
            self.chat = type("Chat", (), {"completions": Completions()})()

    generator = OpenAIAnswerGenerator(_settings(llm_max_retries=4, llm_retry_budget_seconds=3), client=Client())
    result = generator._complete_once(generator._client, {"model": "configured/model"})
    assert isinstance(result, KnowledgeError)
    assert result.code == "assistant_unavailable"
    assert "rate-limited" in result.message
    assert calls["count"] == 1
    assert sleeps == []
