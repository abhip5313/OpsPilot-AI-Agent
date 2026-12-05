"""API tests for the log analysis endpoints (fake Loki, fake embedder, real ChromaDB in a temporary folder)."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import LokiQueryError, LokiUnavailableError, VectorStoreError
from app.main import create_app
from app.rag.service import KnowledgeService
from tests.fakes import RecordingFakeModel
from tests.knowledge_helpers import build_store
from tests.loki_fakes import FakeLoki, entry
from tests.rag_fakes import HashEmbedder

TEXT_URL = "/api/v1/analysis/logs"
LOKI_URL = "/api/v1/analysis/applications/demo-api/logs"
OOM = "java.lang.OutOfMemoryError: Java heap space"


class BrokenStore:
    def search(self, *args: object, **kwargs: object) -> list[object]:
        raise VectorStoreError("boom")

    def stats(self) -> object:
        raise VectorStoreError("boom")


def make_client(service: KnowledgeService, reader: FakeLoki | None = None) -> TestClient:
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(
        settings=Settings(_env_file=None), graph=graph, loki_reader=reader or FakeLoki(), knowledge_service=service
    )
    return TestClient(app)


@pytest.fixture
def service(tmp_path: Path) -> KnowledgeService:
    return KnowledgeService(Settings(_env_file=None), store=build_store(tmp_path), embedder=HashEmbedder())


def test_pasted_text_is_analyzed_and_linked_to_a_guide(service: KnowledgeService) -> None:
    text = f"INFO start\n{OOM}\n{OOM}\nERROR payment 12 failed\n"
    response = make_client(service).post(TEXT_URL, json={"text": text})
    assert response.status_code == 200
    body = response.json()
    assert (body["total_lines"], body["error_lines"]) == (4, 3)
    first = body["signatures"][0]
    assert (first["id"], first["severity"], first["count"]) == ("oom_killed", "critical", 2)
    assert first["guides"][0]["source"] == "kubernetes/oom.md"
    assert "text" not in first["guides"][0]
    assert body["query"] is None and "never instructions" in body["notice"]


def test_guides_can_be_switched_off(tmp_path: Path) -> None:
    broken = KnowledgeService(Settings(_env_file=None), store=BrokenStore(), embedder=HashEmbedder())  # type: ignore[arg-type]
    body = make_client(broken).post(TEXT_URL, json={"text": OOM, "include_guides": False}).json()
    assert body["signatures"][0]["guides"] == [] and body["warnings"] == []


def test_a_broken_knowledge_base_does_not_break_the_analysis() -> None:
    broken = KnowledgeService(Settings(_env_file=None), store=BrokenStore(), embedder=HashEmbedder())  # type: ignore[arg-type]
    response = make_client(broken).post(TEXT_URL, json={"text": OOM})
    assert response.status_code == 200
    body = response.json()
    assert body["signatures"][0]["id"] == "oom_killed" and body["signatures"][0]["guides"] == []
    assert body["warnings"] == ["guides: the knowledge base is not available"]


def test_invalid_text_is_422(service: KnowledgeService) -> None:
    client = make_client(service)
    for payload in [{}, {"text": ""}, {"text": "x" * 50_001}, {"text": 5}, {"text": "ok", "include_guides": "maybe"}]:
        assert client.post(TEXT_URL, json=payload).status_code == 422, payload


def test_loki_logs_are_read_analyzed_and_the_query_is_reported(service: KnowledgeService) -> None:
    reader = FakeLoki(entries=[entry(OOM), entry("INFO ok")])
    response = make_client(service, reader).get(
        LOKI_URL, params={"namespace": "demo", "since_minutes": 60, "limit": 200, "include_guides": "false"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_lines"] == 2 and body["signatures"][0]["id"] == "oom_killed"
    assert body["query"] == '{namespace="demo",application="demo-api"}'
    assert reader.calls == [{"logql": body["query"], "limit": 200, "since_seconds": 3600}]


def test_loki_defaults_and_guides(service: KnowledgeService) -> None:
    reader = FakeLoki(entries=[entry(OOM)])
    body = make_client(service, reader).get(LOKI_URL, params={"namespace": "demo"}).json()
    assert (reader.calls[0]["since_seconds"], reader.calls[0]["limit"]) == (3600, 200)
    assert body["signatures"][0]["guides"][0]["source"] == "kubernetes/oom.md"


def test_loki_problems_are_503_and_502(service: KnowledgeService) -> None:
    down = make_client(service, FakeLoki(error=LokiUnavailableError("x")))
    assert down.get(LOKI_URL, params={"namespace": "demo"}).status_code == 503
    rejected = make_client(service, FakeLoki(error=LokiQueryError("x")))
    assert rejected.get(LOKI_URL, params={"namespace": "demo"}).status_code == 502


def test_invalid_loki_parameters_never_reach_loki(service: KnowledgeService) -> None:
    reader = FakeLoki()
    client = make_client(service, reader)
    assert client.get("/api/v1/analysis/applications/Bad_App/logs", params={"namespace": "demo"}).status_code == 422
    for params in [{}, {"namespace": 'demo"}'}, {"namespace": "demo", "limit": 501}, {"namespace": "demo", "since_minutes": 0}]:
        assert client.get(LOKI_URL, params=params).status_code == 422, params
    assert reader.calls == []


def test_the_log_text_is_not_written_to_the_audit_log(service: KnowledgeService, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="opspilot.audit"):
        make_client(service).post(TEXT_URL, json={"text": f"unique-private-phrase-xyz {OOM}"})
    assert "log_analysis_read" in caplog.text
    assert "unique-private-phrase-xyz" not in caplog.text