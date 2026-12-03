# Development Guide

## Daily workflow

    Set-Location C:\projects\opspilot-ai\backend
    ..\.venv\Scripts\Activate.ps1
    python -m pytest -v -m "not integration"     # fast checks
    python -m pytest -v                          # everything (needs Ollama)

## Conventions

- Python with type hints on all functions
- Pydantic models for all external input and output
- Configuration only through app/core/config.py (never read os.environ elsewhere)
- No secrets in source code; use .env (git-ignored) and .env.example
- Custom errors live in app/core/exceptions.py
- Every security-relevant action calls audit_event()

## How to add a tool

1. Add sample or real logic in app/tools/.
2. Define input with a Pydantic model (use strict patterns for IDs).
3. Decorate with @tool and give it a clear docstring (the model reads it).
4. Return a string (JSON for structured data).
5. Add it to get_read_only_tools() only if it never changes anything.
6. Write unit tests for valid input, invalid input and unknown IDs.
Tools that change infrastructure need the approval workflow (Module 4).

## How to change the LLM provider

Set LLM_PROVIDER in .env. Only "ollama" is implemented. Add new providers in
app/llm/factory.py and cover them with tests.

## Git

Small commits with messages like "feat: ...", "fix: ...", "docs: ...".
Check "git status --short" before committing: .env must never appear.


## Running the event pipeline locally

Requires EVENT_BACKEND=redis in backend/.env and `docker compose up -d` (Redis).
Each command runs in its own terminal, from the backend folder with the venv active:

    uvicorn app.main:app --reload --reload-dir app      # API (webhooks, /api/v1/events)
    python -m app.worker                                # processes queued events with retries
    python -m app.collectors.docker_collector           # turns Docker events into OpsPilot events

The collector only reports containers that carry the label opspilot.application=<application_id>
for an application that is registered.


## Kubernetes pod collector

Needs EVENT_BACKEND=redis and KUBE_CONFIG_PATH in backend/.env (the read-only kubeconfig created by
scripts/refresh-k8s-kubeconfig.ps1). Run in its own terminal from the backend folder:

    python -m app.collectors.k8s_collector

It watches pods that carry the label opspilot.application=<application_id>. If the kind API port
changed after a Docker restart, run scripts/refresh-k8s-kubeconfig.ps1 again.
