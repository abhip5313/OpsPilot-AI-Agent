# Module Completion Tracker

| Module | Description | Status |
|---|---|---|
| 1 | AI Agent Core and Brain | Complete (Gemini provider deferred, optional) |
| 2 | DevOps Tool Integration and Event Collection | Complete (Steps 8-24) |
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


## Module 2 details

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
- Read-only GitHub Actions client and CI/CD API (/api/v1/cicd/applications/{id}/runs and .../runs/{run_id}/jobs): repository taken from the application registry, failed workflow / job / step findings, optional read-only token
- OpenTelemetry tracing of OpsPilot itself (opt-in, OTEL_ENABLED): API requests, outgoing Prometheus / Loki / GitHub calls and one span per evidence source, exported via OTLP/HTTP to a local Jaeger; URL query strings are removed before export

Module 2 is complete. Verified: all unit tests pass; live tests pass against the local kind cluster, Loki, Prometheus and a public GitHub repository.

Known limitations (planned):
- The application registry is sample data (demo-api, demo-web, repositories example/...). Module 4 adds a database registry and onboarding.
- Events reach the Redis queue but nothing consumes them into incidents yet (Module 4).
- No authentication or RBAC on the API (Module 5).
- Loki: after a restart Alloy re-sends about one hour of old logs and Loki answers "entry too far behind" for them. This is harmless locally.
- Kubernetes events in Loki are labelled only by namespace, so application and pod are text filters.
- Evidence matches pods and deployments by name (application or application-suffix).
- GitHub: job logs are not read (only failed job and step names). Without a token the rate limit is 60 requests per hour.
- Grafana dashboards are not part of Module 2; the dashboard comes in Module 5.
- Audit events are only logged (Module 4). Traces in the local Jaeger are in memory only.
- The Real Estate application is not integrated yet: it is deployed and connected after Module 5, as planned.

Next: Module 3 (RAG, memory and intelligence engine).


## Module 3 progress (RAG, Memory and Intelligence Engine)

Plan: embeddings (25), documents and chunking (26), ChromaDB store and ingestion (27), knowledge base content (28),
semantic search API (29), log analysis (30), incident history (31), diagnosis engine (32), agent tools and persistent memory (33), sign-off (34).

Done so far:
- Step 25: Sentence Transformers embedding wrapper (lazy model load, validated input, normalized vectors) and a model check command
- Step 26: knowledge file loader (safe: no symlinks, size limit, UTF-8 only) and heading-aware chunker with overlap; chunk_preview command
- Step 27: local ChromaDB vector store (cosine, model guard, no telemetry), idempotent ingestion (fingerprints, safe replace, optional prune), ingest and ask commands
- Step 28: knowledge base content in knowledge/ (13 troubleshooting guides: Kubernetes x6, Docker x3, GitHub Actions, Terraform x2, HTTP 500), format check test and live retrieval test
- Step 29: read-only knowledge search API (/api/v1/knowledge/search and /stats): validated query, category filter, minimum score, secrets redacted, text cut, untrusted-data notice, lazy opening of model and store, 503 when the model or store is not ready
- Step 30: rule-based log analysis (22 known-problem rules with severity, error and warning counts, clusters of similar errors, secrets redacted) linked to the knowledge guides; POST /api/v1/analysis/logs (pasted text) and GET /api/v1/analysis/applications/{id}/logs (Loki); a missing knowledge base only adds a warning
- Step 31: incident history in a SQLAlchemy database (SQLite file now, PostgreSQL later by DATABASE_URL): record, list, read and update incidents (status life cycle, a resolved incident needs a resolution), secrets redacted, no delete, similar past incidents found by shared log-analysis problems (rule-based score); /api/v1/incidents endpoints
- Step 32: rule-based diagnosis engine: ranked likely causes from pod status, events, metrics and logs (every cause with its evidence lines, confidence and guides), symptom handling, plan of read-only checks and approval-marked changes (never executed), similar past incidents and operator notes; GET /api/v1/diagnosis, POST /api/v1/diagnosis/logs, POST /api/v1/diagnosis/incident
- Step 33: agent tools (search_knowledge, find_similar_incidents, run_diagnosis, recall_notes: read-only, outputs are data), operator notes as long-term memory (/api/v1/memory/notes, written by people, only read by the agent), optional persistent conversations (CHECKPOINT_BACKEND=sqlite)
- Step 34: Module 3 end-to-end tests and sign-off documents


## Module 3 completion (RAG, Memory and Intelligence Engine)

Status: complete.

What Module 3 delivers:
- RAG: Sentence Transformers embeddings, document loader and heading-aware chunker, local ChromaDB store (cosine, model guard, idempotent ingestion), 13 troubleshooting guides (Kubernetes, Docker, CI/CD, Terraform, HTTP 500)
- Read-only knowledge search API
- Log analysis: 22 rules for known problems, error clusters, links from every problem to its guide
- Incident history in a SQLAlchemy database (SQLite now, PostgreSQL by DATABASE_URL), similar past incidents
- Diagnosis engine: evidence of the cluster (pods, events, metrics, logs) becomes ranked causes with evidence, guides and a plan
- Agent memory: short-term (conversations per thread, optional SQLite persistence) and long-term (operator notes)
- Four new read-only agent tools

Questions that OpsPilot can now answer from real evidence (see the diagnosis of demo-api):
- Why is my Kubernetes pod restarting? Why is my Docker container unhealthy? Why did my CI/CD pipeline fail?
- Why does my application return HTTP 500? What caused the deployment failure?

Known limitations (planned):
- The diagnosis is rule based (22 known problems). The language model does not write it. A problem without a rule is not recognised.
- Applications are still found by name (application or application-suffix). The application registry comes in Module 4.
- Similar incidents are found by shared problem ids, not by the meaning of the text.
- No migrations for the incident and notes tables (Alembic comes with PostgreSQL in Module 4).
- Conversations are in RAM unless CHECKPOINT_BACKEND=sqlite is set; the file is not encrypted.
- No authentication or roles on any endpoint, including incidents and notes (Module 5). Keep the server on localhost.
- Nothing is executed: remediation plans are proposals. Approval workflow and controlled execution come in Module 4.
- Docker evidence is not part of the diagnosis bundle yet (only Kubernetes, Prometheus and Loki); a Docker problem is recognised from logs.

Next: Module 4 (multi-application autonomous operations).
