"""The whole of Module 3 in one story: evidence -> log analysis -> guides -> diagnosis -> incident -> memory -> agent."""

from pathlib import Path

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import Settings
from app.incidents.store import SqlIncidentStore
from app.main import create_app
from app.memory.notes import SqlNoteStore
from app.rag.service import KnowledgeService
from app.tools.ops_tools import build_ops_tools
from app.tools.read_only import get_read_only_tools
from tests.fakes import ScriptedToolModel
from tests.knowledge_helpers import build_store
from tests.rag_fakes import HashEmbedder
from tests.unit.test_evidence import full_setup


def test_an_oom_incident_from_first_diagnosis_to_a_remembered_fix(tmp_path: Path) -> None:
    k8s, prometheus, loki = full_setup()
    database = f"sqlite:///{(tmp_path / 'ops.db').as_posix()}"
    incidents = SqlIncidentStore(database)
    notes = SqlNoteStore(database)
    knowledge = KnowledgeService(Settings(_env_file=None), store=build_store(tmp_path / "kb"), embedder=HashEmbedder())
    tools = build_ops_tools(knowledge, incidents, notes, k8s, prometheus, loki)
    call = AIMessage(content="", tool_calls=[{"name": "run_diagnosis", "args": {"namespace": "demo", "application": "demo-api"}, "id": "c1", "type": "tool_call"}])
    model = ScriptedToolModel(script=[call, AIMessage(content="demo-api is out of memory.")])
    graph = build_agent_graph(model, checkpointer=MemorySaver(), tools=[*get_read_only_tools(), *tools])
    api = TestClient(
        create_app(
            settings=Settings(_env_file=None), graph=graph, k8s_reader=k8s, prometheus_reader=prometheus, loki_reader=loki,
            knowledge_service=knowledge, incident_store=incidents, note_store=notes,
        )
    )
    try:
        # 1. the raw evidence is there (Module 2)
        bundle = api.get("/api/v1/evidence/bundle", params={"namespace": "demo", "application": "demo-api"}).json()
        assert bundle["available_sources"] == ["kubernetes", "metrics", "events", "logs"]

        # 2. the knowledge base answers questions (steps 27 to 29)
        hit = api.get("/api/v1/knowledge/search", params={"q": "container memory limit exit code 137"}).json()["hits"][0]
        assert hit["source"] == "kubernetes/oom.md"

        # 3. the logs are analysed (step 30)
        analysis = api.post("/api/v1/analysis/logs", json={"text": "ERROR: out of memory\nINFO ok"}).json()
        assert analysis["signatures"][0]["id"] == "oom_killed"

        # 4. the diagnosis finds the root cause, with guide and plan (step 32)
        first = api.get("/api/v1/diagnosis", params={"namespace": "demo", "application": "demo-api", "environment": "development"}).json()
        assert first["root_cause"]["id"] == "oom_killed" and first["similar_incidents"] == []

        # 5. it is recorded as an incident (step 31) and a person writes down the fix (step 33)
        incident = api.post("/api/v1/diagnosis/incident", json={"namespace": "demo", "application": "demo-api", "environment": "development"}).json()
        api.patch(f"/api/v1/incidents/{incident['id']}", json={"status": "resolved", "root_cause": "Memory limit too low", "resolution": "Raised the limit to 256Mi"})
        api.post("/api/v1/memory/notes", json={"scope": "demo-api", "text": "OOM was fixed by raising the memory limit to 256Mi"})

        # 6. the next time the same problem comes back, OpsPilot remembers
        second = api.get("/api/v1/diagnosis", params={"namespace": "demo", "application": "demo-api", "environment": "development"}).json()
        assert second["similar_incidents"][0]["incident"]["resolution"] == "Raised the limit to 256Mi"
        assert second["operator_notes"] == ["demo-api: OOM was fixed by raising the memory limit to 256Mi"]

        # 7. the agent gets the same answer through its tool (step 33)
        config: RunnableConfig = {"configurable": {"thread_id": "flow"}}
        result = graph.invoke({"messages": [HumanMessage(content="what is wrong with demo-api?")]}, config=config)
        tool_message = next(m for m in result["messages"] if isinstance(m, ToolMessage))
        assert '"id": "oom_killed"' in str(tool_message.content) and "Raised the limit to 256Mi" in str(tool_message.content)
    finally:
        incidents.close()
        notes.close()