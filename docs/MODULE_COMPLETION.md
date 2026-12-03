# Module Completion Tracker

| Module | Description | Status |
|---|---|---|
| 1 | AI Agent Core and Brain | Complete (Gemini provider deferred, optional) |
| 2 | DevOps Tool Integration and Event Collection | In progress (Steps 8-21 done) |
| 3 | RAG, Memory and Intelligence Engine | Not started |
| 4 | Multi-Application Autonomous Operations | Not started |
| 5 | Web Dashboard, Security and Production Readiness | Not started |

## Module 1 details

Delivered:
- Project skeleton, virtual environment, Git history
- Typed settings from environment and .env (pydantic-settings)
- LLM factory and Ollama health check
- LangGraph agent with a model node, a tools node and a tool-round limit
- Short-term conversation memory per thread_id (in-memory checkpointer)
- Four read-only tools with input validation (sample data)
- Tool allowlist and structured audit events
- FastAPI app: /health, /health/ready, /api/v1/chat
- Terminal chat (python -m app.agent.cli)
- 43 tests passing: 39 unit and 4 live integration tests

Known limitations (planned):
- Conversation memory is lost when the server restarts (persistent memory: Module 3)
- Tools return sample data, not real infrastructure (real integrations: Module 2)
- No authentication or RBAC (Module 5)
- Gemini provider is not implemented yet (optional, can be added any time)
- Audit events are written to the log only (database persistence: Module 4)
- A 3B local model is weak at deep reasoning; it is acceptable for tool calling and short answers


## Module 2 progress

Done:
- GitHub webhook receiver with signature check, push / pull_request / workflow_run events
- Normalized OpsEvent model, application identification, deduplication
- Redis queue sink (Docker), retry worker with backoff and dead-letter list (python -m app.worker)
- Read-only Docker integration: containers, health, restarts, OOMKilled, logs (secrets redacted), CPU/memory stats
- Docker event collector (python -m app.collectors.docker_collector): die / oom / restart / unhealthy become OpsEvents in the Redis queue
- Local Kubernetes (kind, context kind-local) with demo workloads (healthy demo-web, OOMKilled demo-api) and a read-only ServiceAccount
- Read-only Kubernetes client and API: namespaces, pods (restarts, CrashLoopBackOff, OOMKilled), deployments, events, logs incl. previous container
- Kubernetes pod collector (python -m app.collectors.k8s_collector): CrashLoopBackOff / OOMKilled / image pull / config errors / failed pods become OpsEvents in the Redis queue
- Prometheus + kube-state-metrics inside kind (k8s/monitoring): pod CPU/memory (cAdvisor), restarts, OOMKilled metrics
- Read-only Prometheus client and metric snapshot API (/api/v1/metrics/targets, /api/v1/metrics/snapshot): OOMKilled, restarts, memory, CPU and replica evidence per namespace
- Loki + Grafana Alloy inside kind (k8s/monitoring): pod logs and Kubernetes events of application namespaces, labelled by namespace, pod, container and application
- Read-only Loki client and log search API (/api/v1/logs/search, /api/v1/logs/applications): validated LogQL, secrets redacted, max 500 lines
- Kubernetes events from Loki, parsed into reason / type / count / message (/api/v1/logs/events), Warning filter
- Evidence bundle (/api/v1/evidence/bundle): pod status, metrics, Kubernetes events and logs of one application in one read-only call, with rule-based findings and per-source warnings

Next: OpenTelemetry.
