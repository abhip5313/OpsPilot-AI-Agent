"""The security endpoints through the real app, with login off and on (Module 5, Step 53)."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.auth.models import Role
from app.auth.policy import required_role
from app.core.config import Settings
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.security_fakes import FAKE_SECRET, misconfig_result, report, secret_result, write

PASSWORD = "Tr0ub4dor&3-horse"
SECRET = "s" * 40


def build(tmp_path: Path, auth: bool = False) -> tuple[TestClient, dict[str, dict[str, str]]]:
    reports = tmp_path / "trivy"
    write(reports, "backend-image.json", report("opspilot-backend:ci", extra=[secret_result(), misconfig_result()]))
    fields: dict[str, object] = {
        "database_url": f"sqlite:///{(tmp_path / 'x.db').as_posix()}",
        "security_reports_dir": str(reports),
        "security_cache_seconds": 0,
    }
    if auth:
        fields.update(auth_enabled=True, auth_jwt_secret=SECRET)
    app = create_app(
        settings=Settings(_env_file=None, **fields),  # type: ignore[arg-type]
        graph=build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver()),
    )
    client = TestClient(app)
    headers: dict[str, dict[str, str]] = {}
    if auth:
        for name, role in {"vera": Role.VIEWER, "olga": Role.OPERATOR}.items():
            app.state.auth_service.create_user(name, PASSWORD, role, actor="test")
            token = client.post("/api/v1/auth/login", json={"username": name, "password": PASSWORD}).json()["access_token"]
            headers[name] = {"Authorization": f"Bearer {token}"}
    return client, headers


def test_summary_reports_and_findings_with_login_off(tmp_path: Path) -> None:
    client, _ = build(tmp_path)
    summary = client.get("/api/v1/security/summary").json()
    assert summary["reports"] == 1 and summary["findings"] == 5 and summary["by_kind"]["secret"] == 1
    reports = client.get("/api/v1/security/reports").json()
    assert reports["directory_exists"] is True and reports["reports"][0]["name"] == "backend-image.json"
    page = client.get("/api/v1/security/findings", params={"severity": "critical"}).json()
    assert page["total"] == 2 and {f["kind"] for f in page["items"]} == {"vulnerability", "secret"}
    assert client.get("/api/v1/security/findings", params={"kind": "misconfiguration"}).json()["items"][0]["line"] == 21
    assert client.get("/api/v1/security/findings", params={"fixable": "true", "q": "openssl"}).json()["total"] == 1


def test_the_secret_itself_is_never_in_an_answer(tmp_path: Path) -> None:
    client, _ = build(tmp_path)
    for path in ("summary", "reports", "findings"):
        assert FAKE_SECRET not in client.get(f"/api/v1/security/{path}").text


@pytest.mark.parametrize(
    "params",
    [
        {"severity": "disaster"},
        {"kind": "rumour"},
        {"report": "../etc/passwd"},
        {"report": "a/b.json"},
        {"report": "notes.txt"},
        {"q": "a;b"},
        {"q": "x" * 65},
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
    ],
)
def test_bad_parameters_are_refused(tmp_path: Path, params: dict[str, object]) -> None:
    client, _ = build(tmp_path)
    assert client.get("/api/v1/security/findings", params=params).status_code == 422


def test_an_unreadable_folder_gives_503_without_the_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = build(tmp_path)

    def refuse(*args: object, **kwargs: object) -> None:
        raise PermissionError(str(tmp_path / "secret-folder"))

    monkeypatch.setattr("app.security.service.os.scandir", refuse)
    response = client.get("/api/v1/security/summary")
    assert response.status_code == 503 and "secret-folder" not in response.text


def test_with_login_on_a_viewer_is_refused_and_an_operator_may_read(tmp_path: Path) -> None:
    client, headers = build(tmp_path, auth=True)
    for path in ("summary", "reports", "findings"):
        url = f"/api/v1/security/{path}"
        assert client.get(url).status_code == 401
        assert client.get(url, headers=headers["vera"]).status_code == 403
        assert client.get(url, headers=headers["olga"]).status_code == 200


def test_the_policy_names_the_security_paths_and_the_api_has_no_write_method(tmp_path: Path) -> None:
    assert required_role("GET", "/api/v1/security/findings") == Role.OPERATOR
    client, _ = build(tmp_path)
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/v1/security/findings").status_code in (404, 405)
    paths = [p for p in client.app.openapi()["paths"] if p.startswith("/api/v1/security")]  # type: ignore[attr-defined]
    assert sorted(paths) == ["/api/v1/security/findings", "/api/v1/security/reports", "/api/v1/security/summary"]
    assert json.dumps(paths)  # the paths are plain strings
