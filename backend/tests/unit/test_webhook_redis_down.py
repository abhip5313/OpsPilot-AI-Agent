"""The webhook must answer 503 (so GitHub retries) when the event store is down."""

import hashlib
import hmac
import json

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from redis import RedisError

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.events.models import OpsEvent
from app.main import create_app
from tests.fakes import RecordingFakeModel

SECRET = "test-secret"
PUSH = {
    "ref": "refs/heads/main",
    "after": "abc123",
    "repository": {"full_name": "example/demo-api"},
    "head_commit": {"id": "abc123", "message": "fix cache"},
    "pusher": {"name": "dev"},
}


class BrokenSink:
    """A sink whose storage is unavailable."""

    def publish(self, event: OpsEvent) -> bool:
        raise RedisError("down")

    def recent(self, limit: int = 50) -> list[OpsEvent]:
        return []


def test_redis_down_returns_503() -> None:
    settings = Settings(_env_file=None, github_webhook_secret=SECRET)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    client = TestClient(create_app(settings=settings, graph=graph, event_sink=BrokenSink()))

    body = json.dumps(PUSH).encode()
    signature = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    response = client.post(
        "/api/v1/webhooks/github",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-GitHub-Event": "push",
            "X-GitHub-Delivery": "d-1",
            "X-Hub-Signature-256": signature,
        },
    )
    assert response.status_code == 503