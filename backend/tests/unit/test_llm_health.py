"""Unit tests for the Ollama health check (no real network)."""

import httpx

from app.core.config import Settings
from app.llm.health import check_ollama


def make_settings() -> Settings:
    return Settings(_env_file=None)


def test_reports_model_available() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]})

    status = check_ollama(make_settings(), transport=httpx.MockTransport(handler))
    assert status.reachable is True
    assert status.model_available is True
    assert status.available_models == ["llama3.2:3b"]


def test_reports_model_missing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": [{"name": "other:1b"}]})

    status = check_ollama(make_settings(), transport=httpx.MockTransport(handler))
    assert status.reachable is True
    assert status.model_available is False


def test_reports_unreachable_server() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    status = check_ollama(make_settings(), transport=httpx.MockTransport(handler))
    assert status.reachable is False
    assert status.error is not None


def test_reports_server_error_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    status = check_ollama(make_settings(), transport=httpx.MockTransport(handler))
    assert status.reachable is False