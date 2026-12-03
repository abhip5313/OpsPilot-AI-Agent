# OpsPilot AI

Autonomous Multi-Application Cloud and DevOps Intelligence Agent.

One central AI agent that monitors many applications (Docker, Kubernetes, CI/CD,
logs, metrics), diagnoses failures, proposes remediation, and executes only
human-approved, allowlisted actions.

## Status

- Module 1 (Agent Core and Brain): complete
- Module 2 (DevOps Tool Integration and Event Collection): complete
- Module 3 (RAG, Memory and Intelligence Engine): next

Details: docs/MODULE_COMPLETION.md

What works today:
- A LangGraph agent with per-conversation memory and a local LLM (Ollama)
- Allowlisted read-only agent tools with audit logging
- GitHub webhook receiver (signature check) and a Redis event pipeline with deduplication, retries and dead-letter list
- Read-only Docker, Kubernetes, Prometheus, Loki and GitHub Actions clients (secrets redacted, fixed queries only)
- Docker and Kubernetes collectors that turn failures (CrashLoopBackOff, OOMKilled, unhealthy, ...) into events
- Local Kubernetes (kind) with demo workloads, Prometheus, Loki and Grafana Alloy
- One evidence call per application: pod status, metrics, Kubernetes events and logs with rule-based findings
- Opt-in OpenTelemetry tracing of OpsPilot itself (local Jaeger)

## Quick start (Windows PowerShell)

    Set-Location C:\projects\opspilot-ai\backend
    ..\.venv\Scripts\Activate.ps1
    python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Then open http://127.0.0.1:8000/docs

Full setup: docs/INSTALLATION.md

## API overview

- /health, /health/ready, /api/v1/chat
- /api/v1/webhooks/github, /api/v1/events
- /api/v1/containers, /api/v1/k8s
- /api/v1/metrics, /api/v1/logs
- /api/v1/evidence/bundle
- /api/v1/cicd/applications/{application_id}/runs

Details: docs/API_DOCUMENTATION.md

## Documentation

- docs/ARCHITECTURE.md
- docs/INSTALLATION.md
- docs/API_DOCUMENTATION.md
- docs/DEVELOPMENT_GUIDE.md
- docs/TESTING_GUIDE.md
- docs/SECURITY.md
- docs/MODULE_COMPLETION.md