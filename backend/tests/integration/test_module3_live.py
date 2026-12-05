"""Live test of Module 3: real embedding model and the project knowledge/ folder, with a fake cluster."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.core.exceptions import EmbeddingError
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.memory.notes import SqlNoteStore
from app.rag.embeddings import SentenceTransformerEmbedder
from app.rag.ingest import ingest_folder
from app.rag.service import KnowledgeService
from app.rag.vector_store import ChromaVectorStore
from tests.fakes import RecordingFakeModel
from tests.unit.test_evidence import full_setup

pytestmark = pytest.mark.integration

KNOWLEDGE = Path(__file__).resolve().parents[3] / "knowledge"


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> TestClient:
    settings = Settings(_env_file=None)
    embedder = SentenceTransformerEmbedder(settings.embedding_model, settings.embedding_device, settings.embedding_batch_size)
    try:
        embedder.embed_query("warm up")
    except EmbeddingError:
        pytest.skip("Embedding model cannot be loaded (internet is needed for the first download)")
    root = tmp_path_factory.mktemp("module3-live")
    store = ChromaVectorStore(root / "chroma", embedder.model_name)
    ingest_folder(KNOWLEDGE, store, embedder)
    database = f"sqlite:///{(root / 'ops.db').as_posix()}"
    k8s, prometheus, loki = full_setup()
    graph = build_agent_graph(RecordingFakeModel(), checkpointer=MemorySaver())
    app = create_app(
        settings=settings, graph=graph, k8s_reader=k8s, prometheus_reader=prometheus, loki_reader=loki,
        knowledge_service=KnowledgeService(settings, store=store, embedder=embedder),
        incident_store=SqlIncidentStore(database), note_store=SqlNoteStore(database),
    )
    return TestClient(app)


def test_the_diagnosis_links_the_root_cause_to_the_real_guide(client: TestClient) -> None:
    body = client.get("/api/v1/diagnosis", params={"namespace": "demo", "application": "demo-api"}).json()
    assert body["status"] == "problem_found" and body["root_cause"]["id"] == "oom_killed"
    sources = [guide["source"] for guide in body["root_cause"]["guides"]]
    assert "kubernetes/oomkilled.md" in sources, sources
    assert body["warnings"] == []


def test_a_logs_only_diagnosis_finds_the_right_guide(client: TestClient) -> None:
    body = client.post("/api/v1/diagnosis/logs", json={"text": "Error: Error acquiring the state lock\n"}).json()
    assert body["root_cause"]["id"] == "terraform_lock"
    assert "terraform/state-lock.md" in [guide["source"] for guide in body["root_cause"]["guides"]]