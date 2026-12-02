"""API tests for the GitHub webhook receiver and the events list."""

import hashlib
import hmac
import json
from typing import Any

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.main import create_app
from tests.fakes import RecordingFakeModel

SECRET = "test-secret"
URL = "/api/v1/webhooks/github"
REPO = {"full_name": "example/demo-api"}

PUSH: dict[str, Any] = {
    "ref": "refs/heads/main",
    "after": "abc123",
    "repository": REPO,
    "head_commit": {"id": "abc123", "message": "fix cache"},
    "pusher": {"name": "dev"},
}
WORKFLOW_FAILED: dict[str, Any] = {
    "action": "completed",
    "repository": REPO,
    "workflow_run": {"id": 99, "name": "CI", "conclusion": "failure", "head_branch": "main", "head_sha": "abc123"},
}


def make_client(secret: str | None = SECRET) -> TestClient:
    settings = Settings(_env_file=None, github_webhook_secret=secret)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph))


def sign(body: bytes) -> str:
    return "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def post_raw(
    client: TestClient,
    event: str | None,
    body: bytes,
    delivery: str | None = "delivery-1",
    signed: bool = True,
):
    headers = {"Content-Type": "application/json"}
    if event:
        headers["X-GitHub-Event"] = event
    if delivery:
        headers["X-GitHub-Delivery"] = delivery
    if signed:
        headers["X-Hub-Signature-256"] = sign(body)
    return client.post(URL, content=body, headers=headers)


def post_event(client: TestClient, event: str, payload: dict[str, Any], delivery: str = "delivery-1"):
    return post_raw(client, event, json.dumps(payload).encode(), delivery=delivery)


def test_not_configured_returns_503() -> None:
    response = post_event(make_client(secret=None), "push", PUSH)
    assert response.status_code == 503


def test_bad_signature_returns_401() -> None:
    client = make_client()
    body = json.dumps(PUSH).encode()
    headers = {
        "X-GitHub-Event": "push",
        "X-GitHub-Delivery": "d1",
        "X-Hub-Signature-256": "sha256=" + "0" * 64,
    }
    response = client.post(URL, content=body, headers=headers)
    assert response.status_code == 401


def test_missing_signature_returns_401() -> None:
    response = post_raw(make_client(), "push", json.dumps(PUSH).encode(), signed=False)
    assert response.status_code == 401


def test_ping_returns_pong() -> None:
    response = post_event(make_client(), "ping", {"zen": "Keep it logically awesome."})
    assert response.status_code == 200
    assert response.json() == {"status": "pong"}


def test_push_is_accepted_and_listed() -> None:
    client = make_client()
    response = post_event(client, "push", PUSH)
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"

    events = client.get("/api/v1/events").json()
    assert len(events) == 1
    assert events[0]["application_id"] == "demo-api"
    assert events[0]["event_type"] == "github.push"
    assert events[0]["environment"] == "staging"


def test_duplicate_delivery_is_not_stored_twice() -> None:
    client = make_client()
    assert post_event(client, "push", PUSH, delivery="same").status_code == 202
    second = post_event(client, "push", PUSH, delivery="same")
    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"
    assert len(client.get("/api/v1/events").json()) == 1


def test_failed_workflow_is_marked_error() -> None:
    client = make_client()
    post_event(client, "workflow_run", WORKFLOW_FAILED)
    events = client.get("/api/v1/events").json()
    assert events[0]["severity_hint"] == "error"


def test_unknown_repository_is_ignored() -> None:
    client = make_client()
    payload = {**PUSH, "repository": {"full_name": "someone/else"}}
    response = post_event(client, "push", payload)
    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    assert client.get("/api/v1/events").json() == []


def test_unsupported_event_is_ignored() -> None:
    response = post_event(make_client(), "issues", {"repository": REPO})
    assert response.status_code == 202
    assert response.json()["status"] == "ignored"


def test_invalid_json_returns_400() -> None:
    response = post_raw(make_client(), "push", b"this is not json")
    assert response.status_code == 400


def test_missing_delivery_header_returns_400() -> None:
    response = post_raw(make_client(), "push", json.dumps(PUSH).encode(), delivery=None)
    assert response.status_code == 400


def test_events_limit_is_validated() -> None:
    response = make_client().get("/api/v1/events?limit=0")
    assert response.status_code == 422
