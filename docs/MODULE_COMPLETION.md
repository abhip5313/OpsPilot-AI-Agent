# Module Completion Tracker

| Module | Description | Status |
|---|---|---|
| 1 | AI Agent Core and Brain | Complete (Gemini provider deferred, optional) |
| 2 | DevOps Tool Integration and Event Collection | Complete (Steps 8-24) |
| 3 | RAG, Memory and Intelligence Engine | Complete |
| 4 | Multi-Application Autonomous Operations | Complete (Steps 35-44) |
| 5 | Web Dashboard, Security and Production Readiness | In progress (Steps 45-55 done) |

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


## Module 4 progress (Multi-Application Autonomous Operations)

Plan: application and cluster registry (35), registry-based identification and multi-cluster readers (36), events to incidents:
detection, classification, correlation (37), automatic root cause analysis and remediation plan (38), severity and alerts (39),
approval workflow and audit log in the database (40), controlled remediation executor (41), verification and incident report (42),
concurrent events from many applications (43), sign-off (44).

Done so far:
- Step 35: application and cluster registry in the database (tables clusters and applications): unique application ids, environment, cluster and namespace per application, optional GitHub repository, active flag (no delete). The demo cluster kind-local and the applications demo-api and demo-web are added on the first start and never overwritten. Endpoints: /api/v1/clusters and /api/v1/applications. A cluster stores only the name of a kubeconfig (credentials_ref), never a path or a secret. Nothing else uses the registry yet: that is Step 36.
- Step 36: the registry is now the source of truth. GitHub webhooks, Kubernetes pod events, Docker events, the collectors and the CI/CD status API identify applications through the registry (only ACTIVE applications; the environment, cluster and namespace come from the database). A pod of an application registered in another cluster is ignored when COLLECTOR_CLUSTER_ID is set. One read-only Kubernetes reader per registered cluster (ClusterReaders: credentials_ref -> KUBE_CONFIGS), and GET /api/v1/clusters/{id}/status checks that a cluster can be reached. Known limits: two active applications that share one repository (staging and production) are not attributed yet; the agent tool get_application_info and the evidence, diagnosis and metrics endpoints still take namespace and application from the caller or from the sample data (moved over in the next steps).
- Step 37: events become incidents. The event worker (python -m app.worker) now runs the incident engine: detection rules (app/incidents/detection.py) decide which events are problems (pod OOMKilled, CrashLoopBackOff, image pull and configuration errors, failed pods, Docker OOM, unhealthy or failed containers, failed GitHub Actions runs) and give each a problem id (the same ids as the log analysis), a cause rank and a starting severity. Correlation: events about the same application and environment within INCIDENT_WINDOW_MINUTES (default 15) join the open or investigating incident instead of opening a new one; a cause (OOMKilled) replaces a symptom (CrashLoopBackOff) in the title; severity only goes up. Recording is atomic and idempotent per event id (table incident_events), so retries never duplicate. GET /api/v1/incidents/{id}/events shows the timeline. The environment comes from the registry. Known limits: one worker process only; severity is still the starting value (Step 39); the root cause analysis is not run automatically yet (Step 38).
- Step 38: automatic root cause analysis. When the worker opens an incident, or an event brings a problem the incident did not have, it runs the evidence-based diagnosis (pod status, events, metrics, logs, guides, similar incidents, notes) for the application, namespace and cluster of the incident, and keeps the whole result (ranked causes with evidence, proposed plan, similar incidents) in the table incident_analyses. The root cause text is written to the incident only if it has none (a person's text is never replaced). The automatic analysis is limited (RCA_MIN_INTERVAL_SECONDS, at most 20 per incident), never raises, and a failed or no-data analysis is kept with the reason. POST /api/v1/incidents/{id}/analyze runs it by hand; GET /api/v1/incidents/{id}/analyses reads the history. The plan only proposes: nothing is executed. Known limit: the analysis runs inside the worker, so one slow cluster delays the next event (Step 43 moves it to a pool). The LLM is not used for the root cause on purpose: every cause must be traceable to evidence; the incident report (Step 42) is built from stored facts only, also without the LLM; the LLM is used in the chat.
- Step 39: severity classification and alerts. The starting severity of a problem (detection.py) is refined by a plain, explainable policy (app/incidents/severity.py): one level higher in production, one level lower in development, one level higher when a container restarted 10 times or more, never below low or above critical (the reasons go to the audit log; SEVERITY_POLICY_ENABLED switches it off). An incident keeps the highest severity of its events, and the store now tells whether an event raised it. Alerts (app/alerts/): when an incident opens, or an open incident gets a higher severity, and the severity is at least ALERT_MIN_SEVERITY (default high), an alert is kept in the table alerts (one per incident, kind and severity, so a retried event never alerts twice) and sent to the channels: the log (always) and an optional webhook (ALERT_WEBHOOK_URL with ALERT_WEBHOOK_FORMAT generic, slack or discord). A failing channel is recorded as failed and never stops the event. The alert is sent before the root cause analysis starts. GET /api/v1/alerts (filters status, severity, incident_id), GET /api/v1/alerts/{id} and POST /api/v1/alerts/{id}/acknowledge. Known limit: the webhook is sent inside the worker (timeout 5 seconds), so a slow webhook delays the next event (Step 43 moves it to a pool).
- Step 40: approval workflow and audit log in the database. A person asks for ONE change (now only a rollout restart of one Deployment) with POST /api/v1/incidents/{id}/approvals (deployment, reason, requested_by). The namespace and the cluster come from the incident and the registry, never from the request. The request is linked to the latest root cause analysis and waits APPROVAL_TTL_MINUTES (default 60) for a decision. POST /api/v1/approvals/{id}/approve or /reject (reject needs a reason) decides it once, with a single conditional UPDATE, so two people cannot both decide. APPROVING CHANGES NOTHING: an approved request is valid for APPROVAL_VALID_MINUTES (default 30) and can be spent once by the controlled executor of Step 41 (mark_used). Statuses: pending, approved, rejected, expired, used (the last two are worked out from the dates). Every request, decision, refused decision and use is written to the table audit_log in the SAME transaction as the change, so there is no decision without its audit record. All other audit records of the API and the worker (AUDIT_DB_ENABLED, default on) are copied to the same table by a logging handler that never breaks a request. GET /api/v1/approvals, GET /api/v1/approvals/{id} and GET /api/v1/audit (filters event, incident_id, application_id). Known limits: there is no login yet (Module 5), so decided_by is a name that the caller gives and not proof of identity; the audit table is only added to and read by this code, but the database itself does not forbid changes.
- Step 41: controlled executor (docs/EXECUTOR_SETUP.md). The first code that can change a cluster, and it can do one thing: a rollout restart of one Deployment (the annotation kubectl.kubernetes.io/restartedAt, like kubectl rollout restart; nothing is deleted). OFF by default (EXECUTOR_ENABLED). It has its OWN kubeconfig per cluster (EXECUTOR_KUBECONFIGS, key = cluster id) with a Role that allows only get and patch on Deployments in the namespace demo (k8s/30-opspilot-executor-rbac.yaml, scripts/make-executor-kubeconfig.ps1); there is no fallback to the default or the read-only kubeconfig. POST /api/v1/approvals/{id}/dry-run and /execute (body: executed_by and the Deployment name typed again) run these checks in order: executor on, confirmation, approval approved + unused + not expired, action in the allowlist (actions.py), namespace not protected and in EXECUTOR_ALLOWED_NAMESPACES, application still registered/active in the same cluster and namespace, cooldown of the same Deployment (EXECUTOR_COOLDOWN_SECONDS, default 300), a writer exists for the cluster, the Deployment exists and is not paused, and the cluster accepts a server-side DRY RUN (dry_run=All). dry-run stops there and spends nothing; execute then spends the approval (atomic, once) BEFORE it applies the change, so a change is made at most once; if the change fails the approval stays spent and a new request is needed. One execution at a time. Every attempt, also a refusal, is saved in the table executions together with its audit record in the same transaction; GET /api/v1/executions and /{id}. Known limits: no login yet (Module 5); the executor does not check whether the change fixed the problem (Step 42); the real-cluster path (kind) is tested by hand, see docs/EXECUTOR_SETUP.md.

- Step 42: verification after the fix and the incident report. POST /api/v1/executions/{id}/verify (body: verified_by, wait_seconds 0 to 600) looks at the cluster with the READ-ONLY reader of the cluster (never the executor's write kubeconfig) and saves a verdict in the table verifications, together with its audit record in the same transaction. Only an execution that really changed the cluster (mode execute, status succeeded, with a restart time) can be verified. The pods of the Deployment are found by name (<deployment>-<hash>-<suffix>); a pod is NEW if it was created after the restart (5 seconds of clock tolerance); old pods are ignored. Verdicts: resolved (rollout complete: ready, updated and no unavailable replicas, and no new pod with a problem), not_resolved (a new pod is in CrashLoopBackOff, OOMKilled, an image or configuration error, or restarted again), pending (the rollout is still running) and unknown (the cluster cannot be read, the Deployment is missing or scaled to 0). While the verdict is pending or unknown the check is repeated every VERIFY_POLL_SECONDS for at most wait_seconds, never more than VERIFY_MAX_WAIT_SECONDS. A verdict resolved also resolves the incident (VERIFY_AUTO_RESOLVE) unless it is already resolved; a resolution that a person wrote is never replaced. GET /api/v1/verifications and /{id}. The report: GET /api/v1/incidents/{id}/report (JSON) or ?format=markdown gives the incident, its events, approvals, executions, verifications, a sorted timeline, the outcome in one sentence and the number of audit records. It is built from stored facts only (no LLM), secrets are redacted again, and stored text cannot break the Markdown layout. Known limits: no login yet (Module 5); a pod that is healthy for a moment and crashes later is judged "resolved" if it is looked at too early (verify again later: every verification is kept); the incident is resolved by a separate write after the check, not in the same transaction as the verification record; the report shows the newest 100 approvals, executions and verifications.

- Step 43: events of many applications at the same time. The worker (python -m app.worker) now runs a pool of event threads (app/events/pool.py, WORKER_CONCURRENCY, default 4). Redis moves an event from the queue to the processing list in one atomic command, so no event is taken twice; the incident store records under a lock, so events of one application that arrive together still join ONE incident. The alert and the automatic root cause analysis moved out of the event thread into a bounded background runner (app/incidents/background.py, BACKGROUND_WORKERS, BACKGROUND_MAX_PENDING): jobs of the same incident never run together, a full waiting room makes the event thread do the job itself (a job is never dropped, so no alert is lost), a failing job is logged and isolated. A slow cluster or webhook now delays one background thread, not the other applications. A Redis error in a thread is logged and retried after a pause; stuck events are moved back to the queue once at start; on stop the threads finish their event and the runner finishes its jobs (WORKER_SHUTDOWN_SECONDS). The Kubernetes reader keeps its API objects behind a lock (a reset in one thread could break a call in another). Known limits: ONE worker process (several processes need a database lock and a processing list per worker; PostgreSQL later); the queue is first in, first out, so one application that sends a storm of events delays the others (no per-application fairness or rate limit yet); the events of the pool and the background jobs are not visible in the dashboard yet (counters are only logged at stop). Tests with fakeredis use polling (block_seconds=0) because fakeredis waits for a blocking read by looping and uses a CPU core; a real Redis blocks inside the server.
- Step 44: Module 4 sign-off. tests/unit/test_module4_flow.py runs the whole story with two applications at the same time: an OOMKilled and a CrashLoopBackOff event go through Redis and the event pool into incidents, alerts are raised, the root cause analysis keeps its plan, nothing is changed in the cluster until a person asks and another approves, a dry run and then the restart are executed, the verification resolves the incident of the application that was fixed and leaves the other open (not_resolved), and each report tells its own story; the audit log holds the trail.

## Module 4 completion (Multi-Application Autonomous Operations)

Status: complete.

What Module 4 delivers:
- Application and cluster registry in the database (unique ids, environment, cluster, namespace, repository); one read-only reader per cluster
- Events become incidents: detection, classification, correlation, severity policy, alerts (log and optional webhook)
- Automatic, evidence-based root cause analysis with a remediation plan that only proposes
- Approval workflow (request, approve, reject, expire, spend once) and an audit log in the database
- Controlled executor: one allowlisted action (rollout restart of one Deployment), off by default, own write kubeconfig, dry run first, approval spent before the change, cooldown
- Verification after the fix, automatic resolving, and an incident report built from stored facts only
- Concurrent processing of the events of many applications

Known limits that remain (Module 5 and later):
- No login or roles: approver and executor names are given by the caller and are not proof of identity (Module 5: authentication and RBAC)
- One worker process; no per-application fairness for event storms
- SQLite by default; PostgreSQL is supported by DATABASE_URL but there are no migrations yet (Alembic)
- The executor can only restart a Deployment in the namespace demo of the local cluster; the real-cluster path is tested by hand (docs/EXECUTOR_SETUP.md)
- A pod that is healthy for a moment and crashes later can be judged "resolved" if verified too early; verify again later
- The root cause is rule based (22 known problems); the language model is used in the chat only
- The Real Estate application is not integrated yet: it comes after Module 5

Next: Module 5 (web dashboard, security and production readiness).

## Module 5 progress

- Step 45: login and roles (backend). New package app/auth (users table, scrypt passwords, JWT tokens, lock-out, role policy), routes /api/v1/auth/status, /login, /me, /password and /api/v1/users, AUTH_* settings, the acting name taken from the token, no self-approval. 54 new tests. AUTH_ENABLED defaults to false so the existing tests and local use do not change; Docker Compose (Step 55) turns it on.
- Step 46: dashboard backend. GET /api/v1/dashboard/overview (incident, alert, approval and registry numbers, the health of the system: healthy, degraded or critical, and the 5 newest incidents), GET /api/v1/dashboard/applications (every application with its state worked out from its active incidents, filter environment) and GET /api/v1/dashboard/stream (live updates with Server-Sent Events: the overview is sent first and again only when something changed). All three only read, so the role viewer is enough (the catch-all read rule of app/auth/policy.py). CORS for the React dashboard (CORS_ALLOWED_ORIGINS, exact origins only, no cookies). The overview is cached for DASHBOARD_CACHE_SECONDS and shared by all viewers. A stream ends after DASHBOARD_STREAM_MAX_SECONDS (the browser reconnects), at most DASHBOARD_STREAM_MAX_CLIENTS streams are open, and while a stream is open the user is checked on every look (a disabled user is cut off within one poll). Known limits: the overview uses about 20 small count queries once per cache period (a single SQL query in Step 55); the stream looks at the database every few seconds and does not get a push from the worker (one process, so no cross-process signal); the application list stops at 500 applications or 500 active incidents and then says truncated.

- Steps 47 to 50: the React dashboard (frontend/, Vite, React, TypeScript). Login page and a token that is kept in memory only, a layout with a menu, the overview with live updates (Server-Sent Events read with fetch()), registered applications and the application detail, deployments, Docker, Kubernetes, CI/CD, logs explorer, metrics, incidents and incident detail, root cause analysis, AI chat, approval center, security (alerts and audit trail) and settings. Pages show only what the role of the user may use: the API stays the one that decides. Tests with Vitest and a fake fetch.
- Step 51: Docker packaging. A Dockerfile for the backend and one for the frontend (built files served by nginx), docker-compose.yml with the profile app (backend, worker, frontend, Redis) bound to 127.0.0.1, containers without extra capabilities and with no-new-privileges, secrets only in deploy.env (never committed; deploy.env.example is the template).
- Step 52: CI and security scanning. .github/workflows/ci.yml with four jobs: backend tests, frontend checks, a Trivy scan of the source (a fixable HIGH or CRITICAL vulnerability, or a secret in the code, fails the build; Dockerfile and Kubernetes problems are only listed) and a build and Trivy scan of both images (a fixable CRITICAL vulnerability fails the build). The token of the workflow is read-only, only two actions are used (checkout and trivy-action) and both are pinned to a full commit SHA, because tags of trivy-action were hijacked in March 2026. .github/dependabot.yml with a cooldown of 7 days, and .trivyignore (a reason and an expiry date above every line). The workflow was checked for YAML syntax only: its first real run happens on GitHub.
- Step 53: security findings in the dashboard. New package app/security reads Trivy JSON reports (schema 2) from SECURITY_REPORTS_DIR (default data/trivy) and the endpoints GET /api/v1/security/summary, /reports and /findings (filters severity, kind, report, fixable, q; role operator). Vulnerabilities, secrets and misconfigurations become findings with severity, file, line, package and fixed version. A secret is reported by rule, file and line only: the matched text is never read. Only plain *.json files directly in the folder are read (no sub-folders, no links), a file over SECURITY_MAX_REPORT_MB is skipped, a broken file is listed with a short reason and hides nothing else, texts are cut and redacted, links must be http(s). OpsPilot never starts a scan: scripts/scan-local.ps1 runs Trivy in a container on the files that Git knows (so .env, deploy.env and secrets are never mounted) and on the images (docker save, no Docker socket) and writes the reports. The Security page got a Scan findings section (numbers by severity, reports, filters, paging). 40 backend tests and 6 frontend tests were added. Known limits: no scan from the UI or on a schedule; the reports of a CI run are kept by the workflow (Step 54) but must be imported by hand; findings are not linked to applications or incidents; no history of earlier scans (only the newest files are read).

- Step 54: the reports of the CI run are kept. .github/workflows/ci.yml writes the Trivy reports as JSON (repo-fs.json, image-backend.json, image-frontend.json: everything CRITICAL, HIGH and MEDIUM, not only what fails the build) BEFORE the gates and keeps them as artifacts for 14 days, so they are kept even when a gate fails the build. The files are written to the temp folder of the runner, so the next scan of the source does not read a report. A third action is used, actions/upload-artifact v7.0.2, pinned to a full commit SHA; the token stays read-only (uploading needs no extra permission). scripts/import-ci-reports.ps1 copies the downloaded artifact zips into backend\data\trivy with the prefix ci- (only plain *.json files with a safe name and under 20 MB), so the Security page shows CI and local reports side by side. New test file tests/unit/test_ci_workflow.py guards the workflow: every action is on a list of three and pinned to a full SHA with a version comment, the token is read-only and no job asks for more, checkout does not keep the token, the gates still fail the build, and every report is saved before its gate with a file name that the report reader accepts (6 tests; they were checked against four deliberately weakened copies of the workflow). Known limits: the artifacts must be downloaded and imported by hand (no automatic download from GitHub, which would need a token inside OpsPilot); the workflow itself has still not run on GitHub when this step was written; a report is kept 14 days.

- Step 55: a lighter overview and a check of the container stack with login. The overview used 39 SQL statements for every new summary (a count per status and per severity, and every page count with its page); now it uses seven (measured on SQLite with an empty database), each number counted in the database: SqlIncidentStore.count_by_status_and_severity (ONE query for all incident numbers, so they can no longer disagree and the retry loop of Step 46 is gone), SqlAlertStore.count_by_severity, SqlApprovalStore.count_pending, SqlRegistryStore.count_applications and count_clusters, plus the list of the 5 newest incidents (a count and a page). The answer of the API did not change: the old tests of the overview pass unchanged, except the one that tested the retry loop, which was removed. tests/unit/test_dashboard_counts.py checks the new counts and fails if one overview needs more than eight statements. Login in Docker was already switched on in Step 51 (deploy.env.example); this step adds scripts/smoke-compose.ps1, which starts nothing but CHECKS a running stack: the dashboard and the API answer, the API refuses a request without a token (401) and a wrong password, the administrator can log in with the password of deploy.env (read there, never printed), and the overview and the security summary answer with the token. Documents: INSTALLATION (whole stack in containers, first login, what to remove after the first start) and SECURITY (HTTPS and the local-only ports). Known limits: the statements were counted on SQLite; there is still no rate limit on /api/v1/chat; the smoke script was written but not run by its author (no Docker in the sandbox).
