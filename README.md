# OpsPilot AI

Autonomous Multi-Application Cloud and DevOps Intelligence Agent.

One central AI agent that monitors many applications (Docker, Kubernetes, CI/CD,
logs, metrics), diagnoses failures, proposes remediation, and executes only
human-approved, allowlisted actions.

## Status

- Module 1 (Agent Core and Brain): complete
- Module 2 (DevOps Tool Integration and Event Collection): complete
- Module 3 (RAG, Memory and Intelligence Engine): complete
- Module 4 (Multi-Application Autonomous Operations): complete
- Module 5 (Web Dashboard, Security and Production Readiness): in progress (steps 45 to 54 done)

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
- Knowledge base (ChromaDB) with 13 troubleshooting guides and a semantic search API
- Rule-based log analysis (22 known problems) linked to the guides
- Diagnosis: ranked likely causes with evidence, guides, a proposed plan and similar past incidents (nothing is executed)
- Incident history (SQLite, later PostgreSQL) and operator notes as long-term memory
- Agent tools for knowledge search, diagnosis, similar incidents and notes (read-only); optional persistent conversations

- Login and roles (viewer, operator, approver, admin), a React dashboard with 15 pages, live overview, Docker packaging, CI with Trivy
- Security findings: Trivy JSON reports (local scan or a CI run) are read by the API and shown on the Security page; secrets are never shown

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
- /api/v1/security/summary, /api/v1/security/reports, /api/v1/security/findings (Trivy reports, role operator)

Details: docs/API_DOCUMENTATION.md

## Documentation

- docs/ARCHITECTURE.md
- docs/INSTALLATION.md
- docs/API_DOCUMENTATION.md
- docs/DEVELOPMENT_GUIDE.md
- docs/TESTING_GUIDE.md
- docs/SECURITY.md
- docs/MODULE_COMPLETION.md
CI keeps its Trivy reports as artifacts; scripts/import-ci-reports.ps1 copies them to the Security page.
