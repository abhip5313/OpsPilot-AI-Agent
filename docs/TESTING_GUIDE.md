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