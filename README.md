# OpsPilot AI

Autonomous Multi-Application Cloud and DevOps Intelligence Agent.

One central AI agent that will monitor many applications (Docker, Kubernetes,
CI/CD, logs, metrics), diagnose failures, propose remediation, and execute only
human-approved, allowlisted actions.

## Status

Module 1 (Agent Core and Brain) is complete. See docs/MODULE_COMPLETION.md.

What works today:
- A LangGraph agent with per-conversation memory
- Local LLM through Ollama (llama3.2:3b by default)
- Four read-only tools backed by sample data, with an allowlist and audit logging
- FastAPI endpoints: /health, /health/ready, /api/v1/chat
- 43 automated tests (39 unit, 4 live integration)

## Quick start (Windows PowerShell)

    Set-Location C:\projects\opspilot-ai\backend
    ..\.venv\Scripts\Activate.ps1
    python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Then open http://127.0.0.1:8000/docs

Full setup: docs/INSTALLATION.md

## Documentation

- docs/ARCHITECTURE.md
- docs/INSTALLATION.md
- docs/API_DOCUMENTATION.md
- docs/DEVELOPMENT_GUIDE.md
- docs/TESTING_GUIDE.md
- docs/SECURITY.md
- docs/MODULE_COMPLETION.md
