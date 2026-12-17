"""Service credential and demo-mode rules that do not open a database."""

import hmac

from relay.api.service_gate import authorize_service, demo_allows


def test_service_comparison_rejects_missing_and_wrong_secrets():
    assert authorize_service("", "expected-secret", demo_mode=False) is False
    assert authorize_service("wrong-secret", "expected-secret", demo_mode=False) is False
    assert authorize_service("expected-secret-extra", "expected-secret", demo_mode=False) is False
    assert authorize_service("expected-secret", "expected-secret", demo_mode=False) is True
    assert authorize_service("expected-secret", "expected-secret", demo_mode=True) is True


def test_service_comparison_uses_constant_time_compare(monkeypatch):
    seen: list[tuple[bytes, bytes]] = []
    original = hmac.compare_digest

    def _capture(left: bytes, right: bytes) -> bool:
        seen.append((left, right))
        return original(left, right)

    monkeypatch.setattr("relay.api.service_gate.hmac.compare_digest", _capture)
    assert authorize_service("nope", "expected-secret", demo_mode=False) is False
    assert seen == [(b"nope", b"expected-secret")]


def test_empty_secret_stays_open_locally_and_fails_closed_in_demo_mode():
    assert authorize_service("", "", demo_mode=False) is True
    assert authorize_service("anything", "", demo_mode=True) is False


def test_demo_mode_allows_reads_and_read_only_queries_only():
    assert demo_allows("GET", "/api/v1/datasets") is True
    assert demo_allows("GET", "/api/v1/workspaces/11111111-1111-4111-8111-111111111111") is True
    assert demo_allows("HEAD", "/api/v1/documents") is True
    assert demo_allows("POST", "/api/v1/assistant/query") is True
    assert demo_allows("POST", "/api/v1/assistant/questions") is True
    assert demo_allows("POST", "/api/v1/datasets/query") is True
    assert demo_allows("POST", "/api/v1/workspaces") is False
    assert demo_allows("PATCH", "/api/v1/workspaces/11111111-1111-4111-8111-111111111111") is False
    assert demo_allows("POST", "/api/v1/imports") is False
    assert demo_allows("POST", "/api/v1/documents") is False
    assert demo_allows("PUT", "/api/v1/datasets/reporting-currency") is False
    assert demo_allows("DELETE", "/api/v1/datasets/11111111-1111-4111-8111-111111111111") is False
    assert demo_allows("POST", "/api/v1/relationships/discover") is False
