# Testing Guide

Run all commands from the backend folder with the virtual environment active.

## Layout

- tests/unit: fast, no network, fake models (39 tests)
- tests/integration: need a running Ollama with the configured model (4 tests,
  marked "integration"; they skip automatically if Ollama is not ready)
- tests/fakes.py: RecordingFakeModel and ScriptedToolModel

## Commands

    python -m pytest -v                          # all 43 tests
    python -m pytest -v -m "not integration"     # unit tests only (39)
    python -m pytest -v -m integration           # live tests only (4)
    python -m pytest tests\unit\test_api.py -v   # one file

Expected: all passed. A full run takes about a minute on CPU because the live
tests call the real model.

## Notes

- A SKIPPED integration test is not a pass: it means Ollama was not ready.
- A live test can fail occasionally because a small model answers badly.
  Re-run once; repeated failures are a real signal.
- Starlette prints a DeprecationWarning from its TestClient. It is harmless.
- Running pytest from the project root ignores backend/pytest.ini. Use backend.

## Troubleshooting

- ModuleNotFoundError: the venv is not active or dependencies are not installed.
- "No module named app": you are not in the backend folder.
