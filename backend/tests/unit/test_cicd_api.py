"""API tests for the read-only CI/CD endpoints (fake GitHub)."""

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import (
    GitHubAuthError,
    GitHubNotFoundError,
    GitHubRateLimitError,
    GitHubRequestError,
    GitHubUnavailableError,
)
from app.main import create_app
from tests.fakes import RecordingFakeModel
from tests.github_fakes import FakeGitHub, job, run

BASE = "/api/v1/cicd/applications"


def make_client(reader: FakeGitHub) -> TestClient:
    settings = Settings(_env_file=None)
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    return TestClient(create_app(settings=settings, graph=graph, github_reader=reader))


def test_runs_endpoint_returns_status_and_findings() -> None:
    reader = FakeGitHub(runs=[run(2, "CI", "failure"), run(1, "CI", "success")])
    response = make_client(reader).get(f"{BASE}/demo-api/runs?branch=main&status=failure&limit=10")
    assert response.status_code == 200
    body = response.json()
    assert (body["application_id"], body["repository"], body["total"], body["failed"]) == (
        "demo-api",
        "example/demo-api",
        2,
        1,
    )
    assert any("failure" in finding for finding in body["findings"])
    assert reader.calls == [{"repository": "example/demo-api", "branch": "main", "status": "failure", "limit": 10}]


def test_runs_defaults_to_20() -> None:
    reader = FakeGitHub()
    make_client(reader).get(f"{BASE}/demo-api/runs")
    assert reader.calls[0]["limit"] == 20


def test_jobs_endpoint() -> None:
    reader = FakeGitHub(jobs=[job(1, "build", "failure", ["Run tests"])])
    response = make_client(reader).get(f"{BASE}/demo-api/runs/42/jobs")
    assert response.status_code == 200
    body = response.json()
    assert body["run_id"] == 42
    assert body["jobs"][0]["failed_steps"] == ["Run tests"]
    assert body["findings"] == ["ci: job build failure at step Run tests"]


def test_unknown_application_is_404() -> None:
    reader = FakeGitHub()
    assert make_client(reader).get(f"{BASE}/nope-app/runs").status_code == 404
    assert reader.calls == []


def test_invalid_input_never_reaches_github() -> None:
    reader = FakeGitHub()
    client = make_client(reader)
    for url in [
        f"{BASE}/Bad_ID/runs",
        f"{BASE}/demo-api/runs?limit=0",
        f"{BASE}/demo-api/runs?limit=51",
        f"{BASE}/demo-api/runs?status=bogus",
        f"{BASE}/demo-api/runs?branch=a b",
        f"{BASE}/demo-api/runs/0/jobs",
        f"{BASE}/demo-api/runs/abc/jobs",
    ]:
        assert client.get(url).status_code == 422, url
    assert reader.calls == []


def test_github_errors_become_http_errors() -> None:
    expected = {
        GitHubNotFoundError("x"): 404,
        GitHubRateLimitError("x"): 429,
        GitHubAuthError("x"): 502,
        GitHubRequestError("x"): 502,
        GitHubUnavailableError("x"): 503,
    }
    for error, status in expected.items():
        client = make_client(FakeGitHub(error=error))
        assert client.get(f"{BASE}/demo-api/runs").status_code == status, error
        assert client.get(f"{BASE}/demo-api/runs/1/jobs").status_code == status, error