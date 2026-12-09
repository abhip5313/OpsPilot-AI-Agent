"""Dashboard endpoints, the live stream, the login rules and CORS through the real app (Module 5, Step 46)."""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.alerts.store import SqlAlertStore
from app.approvals.store import SqlApprovalStore
from app.auth.models import Role
from app.auth.store import SqlUserStore
from app.core.config import Settings
from app.core.exceptions import IncidentStoreError
from app.incidents.models import IncidentCreate
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

PASSWORD = "Tr0ub4dor&3-horse"
SECRET = "s" * 40
ORIGIN = "http://localhost:5173"


@dataclass
class Env:
    client: TestClient
    incidents: SqlIncidentStore
    users: SqlUserStore
    tokens: dict[str, str]

    def as_user(self, name: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[name]}"}


@pytest.fixture
def make_env(tmp_path: Path, request: pytest.FixtureRequest) -> Callable[..., Env]:
    def build(auth: bool = False, **settings_extra: Any) -> Env:
        def url(name: str) -> str:
            return f"sqlite:///{(tmp_path / (name + '.db')).as_posix()}"

        registry = SqlRegistryStore(url("registry"))
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        registry.create_application(
            ApplicationCreate(id="demo-api", name="Demo API", environment="staging", cluster_id="kind-local", namespace="demo")
        )
        incidents = SqlIncidentStore(url("incidents"))
        alerts = SqlAlertStore(url("alerts"))
        approvals = SqlApprovalStore(url("approvals"))
        users = SqlUserStore(url("users"))
        for store in (registry, incidents, alerts, approvals, users):
            request.addfinalizer(store.close)
        fields: dict[str, Any] = {
            "database_url": url("default"),
            "dashboard_cache_seconds": 0,
            "dashboard_stream_poll_seconds": 0.1,
            "dashboard_stream_max_seconds": 1,
            "dashboard_heartbeat_seconds": 0.2,
        }
        if auth:
            fields.update(auth_enabled=True, auth_jwt_secret=SECRET)
        fields.update(settings_extra)
        app = create_app(
            settings=Settings(_env_file=None, **fields),
            graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
            incident_store=incidents,
            registry_store=registry,
            alert_store=alerts,
            approval_store=approvals,
            user_store=users,
        )
        client = TestClient(app)
        tokens: dict[str, str] = {}
        if auth:
            for name, role in {"vera": Role.VIEWER, "adam": Role.ADMIN}.items():
                app.state.auth_service.create_user(name, PASSWORD, role, actor="test")
                login = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD})
                tokens[name] = login.json()["access_token"]
        return Env(client, incidents, users, tokens)

    return build


def new_incident(env: Env, severity: str = "high") -> str:
    return env.incidents.create(
        IncidentCreate(title="Container crash loop", application_id="demo-api", environment="staging", namespace="demo", severity=severity)
    ).id


def read_stream(client: TestClient, headers: dict[str, str] | None = None) -> list[str]:
    with client.stream("GET", "/api/v1/dashboard/stream", headers=headers) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "no-cache" in response.headers["cache-control"]
        return [line for line in response.iter_lines() if line]


# ---- the two summary endpoints ----


def test_overview_and_applications_answer_with_login_off(make_env: Callable[..., Env]) -> None:
    env = make_env()
    new_incident(env, "critical")
    overview = env.client.get("/api/v1/dashboard/overview").json()
    assert overview["health"] == "critical" and overview["incidents"]["active"] == 1
    assert overview["registry"]["applications_active"] == 1 and len(overview["recent_incidents"]) == 1
    apps = env.client.get("/api/v1/dashboard/applications").json()
    assert apps["total"] == 1 and apps["items"][0]["state"] == "critical" and apps["truncated"] is False
    assert env.client.get("/api/v1/dashboard/applications", params={"environment": "production"}).json()["items"] == []
    assert env.client.get("/api/v1/dashboard/applications", params={"environment": "moon"}).status_code == 422


def test_a_broken_database_gives_503_and_no_details(make_env: Callable[..., Env], monkeypatch: pytest.MonkeyPatch) -> None:
    env = make_env()

    def broken(*args: object, **kwargs: object) -> None:
        raise IncidentStoreError("password=hunter2 at /secret/path")

    monkeypatch.setattr(env.incidents, "list_incidents", broken)
    response = env.client.get("/api/v1/dashboard/overview")
    assert response.status_code == 503 and "hunter2" not in response.text and "/secret" not in response.text


# ---- the live stream ----


def test_the_stream_sends_the_overview_first_and_ends_after_the_time_limit(make_env: Callable[..., Env]) -> None:
    env = make_env()
    lines = read_stream(env.client)
    assert lines[0].startswith("retry:")
    assert "event: overview" in lines and any(line.startswith("data: {") for line in lines)
    assert lines[-2:] == ["event: bye", 'data: {"reason": "max_duration"}']
    assert env.client.app.state.stream_limiter.active == 0  # type: ignore[attr-defined]  # the slot is back


def test_a_change_while_the_stream_is_open_arrives_as_a_new_overview(make_env: Callable[..., Env]) -> None:
    env = make_env(dashboard_stream_max_seconds=2)
    timer = threading.Timer(0.5, new_incident, args=(env, "critical"))
    timer.start()
    try:
        lines = read_stream(env.client)
    finally:
        timer.join()
    assert lines.count("event: overview") >= 2  # the first one is the empty system; more can follow while the numbers settle
    assert '"health":"critical"' in [line for line in lines if '"generated_at"' in line][-1]  # the last one has the incident


def test_too_many_streams_get_429(make_env: Callable[..., Env]) -> None:
    env = make_env(dashboard_stream_max_clients=1)
    limiter = env.client.app.state.stream_limiter  # type: ignore[attr-defined]
    held = limiter.acquire()
    assert held is not None
    response = env.client.get("/api/v1/dashboard/stream")
    assert response.status_code == 429 and response.headers["retry-after"] == "10"
    limiter.release(held)
    assert read_stream(env.client)[0].startswith("retry:")


# ---- login and roles ----


def test_the_dashboard_needs_a_login_but_a_viewer_is_enough(make_env: Callable[..., Env]) -> None:
    env = make_env(auth=True)
    for path in ("/api/v1/dashboard/overview", "/api/v1/dashboard/applications", "/api/v1/dashboard/stream"):
        assert env.client.get(path).status_code == 401, path
    assert env.client.get("/api/v1/dashboard/overview", headers=env.as_user("vera")).status_code == 200
    assert env.client.get("/api/v1/dashboard/applications", headers=env.as_user("vera")).status_code == 200
    assert "event: overview" in read_stream(env.client, env.as_user("vera"))


def test_a_stream_ends_when_its_user_is_disabled(make_env: Callable[..., Env]) -> None:
    env = make_env(auth=True, dashboard_stream_max_seconds=30)
    timer = threading.Timer(0.5, env.users.update, args=("vera",), kwargs={"disabled": True})
    timer.start()
    try:
        lines = read_stream(env.client, env.as_user("vera"))  # would take 30 seconds if the check did not work
    finally:
        timer.join()
    assert lines[-2:] == ["event: bye", 'data: {"reason": "login"}']


# ---- CORS ----


def preflight(client: TestClient, origin: str, method: str = "GET", headers: str = "authorization") -> Any:
    return client.options(
        "/api/v1/dashboard/overview",
        headers={"Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers},
    )


def test_the_dashboard_origin_may_call_the_api_and_others_may_not(make_env: Callable[..., Env]) -> None:
    env = make_env()
    ok = preflight(env.client, ORIGIN)
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == ORIGIN
    assert "access-control-allow-credentials" not in ok.headers  # tokens are sent in a header, never as a cookie
    assert "authorization" in ok.headers["access-control-allow-headers"].lower()
    bad = preflight(env.client, "http://evil.example")
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers
    assert "access-control-allow-origin" not in env.client.get("/api/v1/dashboard/overview", headers={"Origin": "http://evil.example"}).headers
    assert env.client.get("/api/v1/dashboard/overview", headers={"Origin": ORIGIN}).headers["access-control-allow-origin"] == ORIGIN


def test_with_login_on_the_preflight_passes_and_a_401_can_still_be_read_by_the_page(make_env: Callable[..., Env]) -> None:
    env = make_env(auth=True)
    assert preflight(env.client, ORIGIN).status_code == 200  # the browser sends it without a token
    denied = env.client.get("/api/v1/dashboard/overview", headers={"Origin": ORIGIN})
    assert denied.status_code == 401 and denied.headers["access-control-allow-origin"] == ORIGIN
    assert "www-authenticate" in denied.headers["access-control-expose-headers"].lower()


def test_cors_can_be_switched_off_and_the_origin_list_is_checked() -> None:
    assert Settings(_env_file=None, cors_allowed_origins=[]).cors_allowed_origins == []
    for bad in ("*", "http://localhost:5173/", "http://localhost:5173/app", "localhost:5173", "ftp://example.com"):
        with pytest.raises(ValueError):
            Settings(_env_file=None, cors_allowed_origins=[bad])
    assert Settings(_env_file=None, cors_allowed_origins=[ORIGIN, ORIGIN]).cors_allowed_origins == [ORIGIN]


def test_origins_come_from_the_environment_as_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", '["https://ops.example.com", "http://localhost:8080"]')
    assert Settings(_env_file=None).cors_allowed_origins == ["https://ops.example.com", "http://localhost:8080"]
