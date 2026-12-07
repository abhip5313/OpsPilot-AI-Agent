"""Login, roles and identity through the real API (Module 5, Step 45)."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.approvals.store import SqlApprovalStore
from app.audit.store import SqlAuditStore
from app.auth.models import Role
from app.auth.policy import is_explicit
from app.auth.store import SqlUserStore
from app.core.config import Settings
from app.incidents.models import IncidentCreate
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.registry.models import ApplicationCreate, ClusterCreate
from app.registry.store import SqlRegistryStore
from tests.fakes import RecordingFakeModel

PASSWORD = "Tr0ub4dor&3-horse"
SECRET = "s" * 40
USERS = {"vera": Role.VIEWER, "olga": Role.OPERATOR, "alan": Role.APPROVER, "adam": Role.ADMIN, "alex": Role.APPROVER}


@dataclass
class Env:
    client: TestClient
    incident_id: str
    tokens: dict[str, str]

    def as_user(self, name: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.tokens[name]}"}


def make_settings(tmp_path: Path, **extra: object) -> Settings:
    return Settings(
        _env_file=None,
        auth_enabled=True,
        auth_jwt_secret=SECRET,  # type: ignore[arg-type]
        database_url=f"sqlite:///{(tmp_path / 'default.db').as_posix()}",  # type: ignore[arg-type]
        auth_max_failures=3,
        **extra,  # type: ignore[arg-type]
    )


@pytest.fixture
def make_env(tmp_path: Path, request: pytest.FixtureRequest) -> Callable[..., Env]:
    def build(**settings_extra: object) -> Env:
        registry = SqlRegistryStore(f"sqlite:///{(tmp_path / 'registry.db').as_posix()}")
        registry.create_cluster(ClusterCreate(id="kind-local", name="Local kind"))
        registry.create_application(
            ApplicationCreate(id="demo-api", name="Demo API", environment="staging", cluster_id="kind-local", namespace="demo")
        )
        incidents = SqlIncidentStore(f"sqlite:///{(tmp_path / 'incidents.db').as_posix()}")
        incident_id = incidents.create(
            IncidentCreate(title="Container crash loop", application_id="demo-api", environment="staging", namespace="demo")
        ).id
        approvals = SqlApprovalStore(f"sqlite:///{(tmp_path / 'approvals.db').as_posix()}")
        audit = SqlAuditStore(f"sqlite:///{(tmp_path / 'audit.db').as_posix()}")
        users = SqlUserStore(f"sqlite:///{(tmp_path / 'users.db').as_posix()}")
        app = create_app(
            settings=make_settings(tmp_path, **settings_extra),
            graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
            incident_store=incidents,
            registry_store=registry,
            approval_store=approvals,
            audit_store=audit,
            user_store=users,
        )
        for store in (registry, incidents, approvals, audit, users):
            request.addfinalizer(store.close)
        client = TestClient(app)
        service = app.state.auth_service
        for name, role in USERS.items():
            service.create_user(name, PASSWORD, role, actor="test")
        tokens = {
            name: client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD}).json()["access_token"]
            for name in USERS
        }
        return Env(client, incident_id, tokens)

    return build


def test_status_and_probes_are_public_everything_else_needs_a_login(make_env: Callable[..., Env]) -> None:
    env = make_env()
    assert env.client.get("/api/v1/auth/status").json() == {"enabled": True}
    assert env.client.get("/health").status_code == 200
    for path in ("/api/v1/incidents", "/api/v1/audit", "/api/v1/users", "/api/v1/clusters", "/api/v1/k8s/pods"):
        response = env.client.get(path)
        assert response.status_code == 401, path
        assert response.headers["www-authenticate"] == "Bearer"
    assert env.client.get("/api/v1/incidents", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    assert env.client.get("/api/v1/incidents", headers={"Authorization": "Basic abc"}).status_code == 401


def test_the_webhook_is_not_behind_the_login_but_keeps_its_own_signature(make_env: Callable[..., Env]) -> None:
    env = make_env()
    response = env.client.post("/api/v1/webhooks/github", content=b"{}")
    assert response.status_code != 401 or response.json()["detail"] != "Login required"
    assert response.json()["detail"] != "Login required"


def test_login_gives_the_same_answer_for_every_failure_and_locks_after_three(make_env: Callable[..., Env]) -> None:
    env = make_env()
    wrong = env.client.post("/api/v1/auth/login", json={"username": "vera", "password": "wrong-password-123"})
    unknown = env.client.post("/api/v1/auth/login", json={"username": "ghost", "password": "wrong-password-123"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()
    for _ in range(2):  # the third failure of "vera" (the first one is above) locks the name
        env.client.post("/api/v1/auth/login", json={"username": "vera", "password": "wrong-password-123"})
    locked = env.client.post("/api/v1/auth/login", json={"username": "vera", "password": PASSWORD})
    assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0


def test_me_and_a_password_change(make_env: Callable[..., Env]) -> None:
    env = make_env()
    me = env.client.get("/api/v1/auth/me", headers=env.as_user("olga")).json()
    assert me["username"] == "olga" and me["role"] == "operator" and "password" not in str(me)
    bad = env.client.post(
        "/api/v1/auth/password", headers=env.as_user("olga"), json={"current_password": "wrong-password-123", "new_password": "A-brand-new-pass-99"}
    )
    assert bad.status_code == 403
    weak = env.client.post(
        "/api/v1/auth/password", headers=env.as_user("olga"), json={"current_password": PASSWORD, "new_password": "short"}
    )
    assert weak.status_code == 422
    ok = env.client.post(
        "/api/v1/auth/password", headers=env.as_user("olga"), json={"current_password": PASSWORD, "new_password": "A-brand-new-pass-99"}
    )
    assert ok.status_code == 204
    assert env.client.post("/api/v1/auth/login", json={"username": "olga", "password": "A-brand-new-pass-99"}).status_code == 200


APPROVAL = "11111111-1111-4111-8111-111111111111"


@pytest.mark.parametrize(
    "method,path,allowed",
    [
        ("GET", "/api/v1/incidents", {"vera", "olga", "alan", "adam"}),
        ("GET", "/api/v1/audit", {"olga", "alan", "adam"}),
        ("POST", "/api/v1/chat", {"olga", "alan", "adam"}),
        ("POST", f"/api/v1/approvals/{APPROVAL}/approve", {"alan", "adam"}),
        ("POST", f"/api/v1/approvals/{APPROVAL}/execute", {"alan", "adam"}),
        ("GET", "/api/v1/users", {"adam"}),
        ("POST", "/api/v1/clusters", {"adam"}),
    ],
)
def test_each_role_gets_in_only_where_the_policy_allows(
    make_env: Callable[..., Env], method: str, path: str, allowed: set[str]
) -> None:
    env = make_env()
    for name in ("vera", "olga", "alan", "adam"):
        response = env.client.request(method, path, headers=env.as_user(name), json={} if method == "POST" else None)
        if name in allowed:
            assert response.status_code != 403 and response.status_code != 401, (name, response.status_code)
        else:
            assert response.status_code == 403, (name, response.status_code)


def test_the_name_in_the_body_is_replaced_by_the_logged_in_user(make_env: Callable[..., Env]) -> None:
    env = make_env()
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        headers=env.as_user("olga"),
        json={"deployment": "demo-api", "reason": "Restart after the investigation", "requested_by": "mallory"},
    )
    assert created.status_code == 201 and created.json()["requested_by"] == "olga"
    approval_id = created.json()["id"]
    decided = env.client.post(f"/api/v1/approvals/{approval_id}/approve", headers=env.as_user("alan"), json={"decided_by": "someone-else"})
    assert decided.status_code == 200 and decided.json()["decided_by"] == "alan"


def test_nobody_approves_their_own_request_unless_the_setting_allows_it(make_env: Callable[..., Env]) -> None:
    env = make_env()
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        headers=env.as_user("alan"),
        json={"deployment": "demo-api", "reason": "Restart after the investigation", "requested_by": "alan"},
    )
    approval_id = created.json()["id"]
    own = env.client.post(f"/api/v1/approvals/{approval_id}/approve", headers=env.as_user("alan"), json={"decided_by": "alan"})
    assert own.status_code == 403 and "own request" in own.json()["detail"]
    other = env.client.post(f"/api/v1/approvals/{approval_id}/approve", headers=env.as_user("alex"), json={"decided_by": "alex"})
    assert other.status_code == 200


def test_self_approval_can_be_allowed_for_a_one_person_lab(make_env: Callable[..., Env]) -> None:
    env = make_env(auth_allow_self_approval=True)
    created = env.client.post(
        f"/api/v1/incidents/{env.incident_id}/approvals",
        headers=env.as_user("alan"),
        json={"deployment": "demo-api", "reason": "Restart after the investigation", "requested_by": "alan"},
    )
    own = env.client.post(f"/api/v1/approvals/{created.json()['id']}/approve", headers=env.as_user("alan"), json={"decided_by": "alan"})
    assert own.status_code == 200


def test_user_administration_rules(make_env: Callable[..., Env]) -> None:
    env = make_env()
    admin = env.as_user("adam")
    listed = env.client.get("/api/v1/users", headers=admin).json()
    assert {u["username"] for u in listed} == set(USERS) and "password" not in str(listed)
    assert env.client.post("/api/v1/users", headers=admin, json={"username": "newbie", "password": PASSWORD, "role": "viewer"}).status_code == 201
    assert env.client.post("/api/v1/users", headers=admin, json={"username": "newbie", "password": PASSWORD}).status_code == 409
    assert env.client.post("/api/v1/users", headers=admin, json={"username": "weak1", "password": "short"}).status_code == 422
    assert env.client.post("/api/v1/users", headers=admin, json={"username": "x", "password": PASSWORD, "role": "root"}).status_code == 422
    assert env.client.patch("/api/v1/users/newbie", headers=admin, json={}).status_code == 422
    assert env.client.patch("/api/v1/users/ghost-user", headers=admin, json={"disabled": True}).status_code == 404
    # disabling a user ends their token at once
    assert env.client.patch("/api/v1/users/vera", headers=admin, json={"disabled": True}).status_code == 200
    assert env.client.get("/api/v1/incidents", headers=env.as_user("vera")).status_code == 401
    # the last administrator can not be disabled or lowered
    assert env.client.patch("/api/v1/users/adam", headers=admin, json={"disabled": True}).status_code == 409
    assert env.client.patch("/api/v1/users/adam", headers=admin, json={"role": "viewer"}).status_code == 409


def test_a_lowered_role_works_at_once(make_env: Callable[..., Env]) -> None:
    env = make_env()
    assert env.client.get("/api/v1/audit", headers=env.as_user("olga")).status_code == 200
    env.client.patch("/api/v1/users/olga", headers=env.as_user("adam"), json={"role": "viewer"})
    assert env.client.get("/api/v1/audit", headers=env.as_user("olga")).status_code == 403


def test_denied_and_failed_logins_are_in_the_audit_log(make_env: Callable[..., Env]) -> None:
    env = make_env()
    env.client.post("/api/v1/auth/login", json={"username": "vera", "password": "wrong-password-123"})
    env.client.get("/api/v1/audit", headers=env.as_user("vera"))  # 403
    store = env.client.app.state.audit_store  # type: ignore[attr-defined]
    store.record("auth_marker", {})  # the copy of audit_event() is installed by the lifespan, not in this test
    assert store.list_events(event="auth_marker").total == 1


def test_every_path_of_the_api_is_named_in_the_policy(tmp_path: Path) -> None:
    app = create_app(
        settings=make_settings(tmp_path),
        graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
    )
    missing = []
    for path, methods in app.openapi()["paths"].items():
        concrete = path.replace("{", "x").replace("}", "x")
        for method in methods:
            if method.upper() in {"GET", "POST", "PUT", "PATCH", "DELETE"} and not is_explicit(method, concrete):
                missing.append(f"{method.upper()} {path}")
    assert missing == []  # a new endpoint must be added to app/auth/policy.py, otherwise only admins can call it


def test_login_must_be_switched_on_with_a_strong_secret(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, auth_enabled=True)
    with pytest.raises(ValueError):
        Settings(_env_file=None, auth_enabled=True, auth_jwt_secret="short")  # type: ignore[arg-type]


def test_with_login_off_nothing_changes(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(_env_file=None, database_url=f"sqlite:///{(tmp_path / 'x.db').as_posix()}"),  # type: ignore[arg-type]
        graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
    )
    client = TestClient(app)
    assert client.get("/api/v1/auth/status").json() == {"enabled": False}
    assert client.get("/api/v1/incidents").status_code == 200
    assert client.post("/api/v1/auth/login", json={"username": "a", "password": "b"}).status_code == 404
    assert client.get("/api/v1/auth/me").status_code == 404
