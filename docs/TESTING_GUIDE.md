# Testing Guide

Run all commands from the backend folder with the virtual environment active.

    Set-Location C:\projects\opspilot-ai\backend

## Layout

- tests/unit: fast, no network, no cluster. Fake models and fake readers.
- tests/integration: live tests, marked "integration". Each one skips itself if its service is not reachable.
- Fakes: tests/fakes.py (chat models), tests/loki_fakes.py, tests/prom_fakes.py, tests/github_fakes.py.
  Docker and Kubernetes fakes live inside their test files.

## Commands

    pytest tests\unit -q                           # all unit tests (the normal check before a commit)
    pytest -m integration -v                       # all live tests (skipped ones are not passes)
    pytest tests\integration\test_loki_live.py -v  # one live file
    pytest tests\unit\test_evidence.py -v          # one unit file

## What the live tests need

| Live test file | Needs |
|---|---|
| test_ollama_live, test_agent_live, test_agent_tools_live, test_api_live | Ollama running with the configured model |
| test_docker_live | Docker Desktop running |
| test_prometheus_live | kind cluster + `kubectl --context kind-local -n monitoring port-forward svc/prometheus 9090:9090` |
| test_loki_live, test_loki_events_live | kind cluster + `kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100` |
| test_github_live | Internet (public repository, no token, 60 requests per hour) |
| test_rag_live, test_knowledge_live, test_knowledge_api_live, test_analysis_live | The embedding model (internet only for the first download, about 90 MB) |

## Notes

- A SKIPPED live test is not a pass: it means the service was not ready.
- A live test with the LLM can fail occasionally because a small model answers badly. Re-run once.
- Starlette prints a DeprecationWarning from its TestClient. It is harmless.
- Running pytest from the project root ignores backend/pytest.ini. Use the backend folder.

## Troubleshooting

- ModuleNotFoundError: the venv is not active or dependencies are not installed (`pip install -r requirements.txt`).
- "No module named app": you are not in the backend folder.
- Loki live tests skip: the port-forward is closed. Open it again.
- Collection errors that mention one missing name: a recent edit imported it from the wrong module. Read the last line of the error.

## Module 3 test overview

Unit tests (no network, no cluster; the real ChromaDB and SQLite run in temporary folders, a fake embedder replaces the model):

    pytest tests\unit -q

New in Module 3: test_vector_store, test_rag_ingest, test_knowledge_base, test_knowledge_search, test_knowledge_api,
test_log_analyzer, test_analysis_api, test_incident_store, test_incidents_api, test_diagnosis, test_notes_store,
test_memory_diagnosis_api, test_ops_tools, test_checkpoint (SQLite part is skipped if langgraph-checkpoint-sqlite is not installed),
test_module3_flow (the whole story in one test).

Live tests (the real embedding model; internet only for the first download):

    pytest tests\integration\test_rag_live.py tests\integration\test_knowledge_live.py tests\integration\test_knowledge_api_live.py tests\integration\test_analysis_live.py tests\integration\test_module3_live.py -v

If a live test fails because the right guide is not in the results, the wording of a rule query (analysis/signatures.py)
or of a guide (knowledge/) needs a small change: it is not a code error.

## Step 42 tests

    pytest tests\unit\test_verification_checks.py tests\unit\test_verification_store.py tests\unit\test_rollout_verifier.py tests\unit\test_verifications_api.py tests\unit\test_incident_report.py -v

They use a fake read-only cluster and real SQLite files: no cluster, Redis or model is needed.

## Step 43 and 44 tests

    pytest tests\unit\test_background_runner.py tests\unit\test_event_pool.py tests\unit\test_concurrent_incidents.py tests\unit\test_module4_flow.py -v

Concurrency: threads, a shared SQLite file and fakeredis; no cluster, Redis or model is needed. The tests wait for results
(events drained, jobs idle) and never for a fixed time, so they are stable. fakeredis loops while it waits for a blocking
read, so these tests poll (block_seconds=0); a real Redis blocks inside the server.

Live check of the worker with the real Redis (Docker) and kind: start Redis, run python -m app.worker, publish events of
two applications and read /api/v1/incidents. Stop with Ctrl+C: the log shows how many events were taken.

## Step 45 tests

    pytest tests\unit\test_auth_basics.py tests\unit\test_auth_service.py tests\unit\test_auth_api.py -v

test_auth_api.py also checks that every path of the API is named in app/auth/policy.py. If you add an endpoint and this test fails, add a rule for it.

## Step 46 tests

```powershell
cd backend
python -m pytest tests\unit\test_dashboard_service.py tests\unit\test_dashboard_stream.py tests\unit\test_dashboard_api.py -v
```

## Step 53 tests

```powershell
cd backend
python -m pytest tests\unit\test_trivy_parser.py tests\unit\test_security_service.py tests\unit\test_security_api.py -v
cd ..\frontend
npm test
```

The backend tests use small fake Trivy reports (tests/security_fakes.py): no Docker and no Trivy are needed. They check the parser (schema, odd values,
secrets never shown, texts cut and redacted), the folder reader (links and sub-folders ignored, size and count limits, broken files, cache) and the API
(filters, bad parameters, 503 without a path, roles). The frontend tests are in src/pages/step53.test.tsx. The real scan is a manual check:
run scripts\scan-local.ps1 and open the Security page.

## Step 54 tests

```powershell
cd backend
python -m pytest tests\unit\test_ci_workflow.py -v
```

The 6 tests read .github/workflows/ci.yml and check its rules (see docs/SECURITY.md). They need PyYAML, which is installed with LangChain. They do not run the
workflow: the real check is the run on GitHub (Actions tab). After a green run the three artifacts must be listed at the bottom of the run page.

## Step 55 tests

```powershell
cd backend
python -m pytest tests\unit\test_dashboard_counts.py tests\unit\test_dashboard_service.py tests\unit\test_dashboard_api.py -v
```

test_dashboard_counts.py checks the new grouped counts of the four stores (an expired request is not pending, an inactive application is counted but not active)
and that one overview needs at most eight SQL statements. The container check is manual: `.\scripts\smoke-compose.ps1` with the stack running.
