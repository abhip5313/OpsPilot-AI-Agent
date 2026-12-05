# Security

## Principles

Read-only first. The LLM never gets a shell. Sensitive actions need explicit
human approval. Everything important is audited.

## Controls in place (Module 1)

- Tool allowlist: only tools registered at startup can run; unknown tool names
  are denied and audited (event: tool_denied).
- Input validation: tool arguments are validated by Pydantic (ID pattern,
  line limits). Invalid input returns an error, never reaches the tool body.
- Read-only tools: nothing can change infrastructure.
- Tool-loop limit: after max_tool_rounds the model is called without tools.
- Audit events (JSON, logger "opspilot.audit"): chat_request, chat_failed,
  tool_call, tool_denied, tool_error. Arguments are logged; tool output is not
  (only its size).
- Secrets: loaded from environment or .env; .env is git-ignored; API keys use
  SecretStr and do not appear in repr or logs.
- API input limits: message length 1 to 4000, strict thread_id pattern.
- Errors: model failures return a generic 502 without internal details.
- The server binds to 127.0.0.1 in all documented commands.

## Known gaps (planned)

- No authentication or RBAC: do not expose the server beyond localhost (Module 5).
- Audit events are only logged, not stored durably (Module 4).
- Prompt injection: logs and other external text will later reach the model.
  They must be treated as untrusted data, and the model's tools must stay
  restricted (Modules 2 to 4).
- Conversation memory is in RAM and not encrypted (Module 3).
- No rate limiting on /api/v1/chat (Module 5).
- Dependency and image scanning with Trivy and CI checks (Module 5).

## Rules for future modules

- Any restart, rollback, deployment, Terraform apply or deletion requires
  explicit human approval and an audit record.
- Executors run only allowlisted commands with validated arguments, never a
  free-form shell.
- Never log secrets, tokens or full environment dumps.

## Reporting

This is a learning project. Record issues in the project repository.


## Kubernetes access

OpsPilot AI uses a dedicated ServiceAccount (opspilot-reader, see k8s/20-opspilot-rbac.yaml)
that may only get / list / watch namespaces, nodes, pods, pod logs, events, services and
workloads. It cannot read Secrets and cannot create, change or delete anything.
The generated kubeconfig lives in secrets/ and is git-ignored.


## Module 2 integrations

| Integration | What it may do | Protection |
|---|---|---|
| GitHub webhook | Receive push, pull_request and workflow_run events | HMAC-SHA256 signature check, size limit, fails closed (503) if no secret is set |
| Docker | Read containers, health, logs, stats | Read-only SDK calls only, secrets redacted |
| Kubernetes | get / list / watch of pods, events, logs, workloads | Dedicated ServiceAccount (k8s/20-opspilot-rbac.yaml), no Secrets, no write verbs |
| Prometheus | Run fixed PromQL templates | Only the namespace varies, validated as a DNS label |
| Loki | Run fixed LogQL templates | Validated labels, escaped and length-limited text filter, 500 lines and 48 hours maximum |
| GitHub Actions API | GET workflow runs and jobs | Repository from the registry, optional fine-grained token with Actions Read-only |
| OpenTelemetry | Send spans of OpsPilot itself | Off by default, /health not traced, URL query strings removed, no Authorization header |

- Logs, events and GitHub text are redacted for passwords, tokens and keys (app/core/redact.py) before they reach an API response.
- Ports of Redis and Jaeger are bound to 127.0.0.1 only.
- secrets/ (generated kubeconfig) and .env are git-ignored. Check `git status` before every commit.
- Collectors and clients never change anything. Remediation does not exist yet and will need explicit approval (Module 4).

## Module 2 known gaps (planned)

- Still no authentication or RBAC on the API: keep the server on localhost (Module 5).
- Log lines and events will reach the LLM in Module 3 and 4: they stay untrusted data, and the model's tools stay read-only.
- Audit records are only logged, not stored (Module 4).
- GitHub fine-grained tokens expire: set a short expiry and rotate it.


## Knowledge base (Module 3)

- The knowledge API is read-only. It never writes to the knowledge base: building it is a local command (`python -m app.rag.ingest`).
- Retrieved guide text is untrusted data. It can contain instructions (written by mistake or on purpose), so every search result carries a notice, and the agent must show it as evidence and never obey it.
- Likely secrets in retrieved text are redacted (app/core/redact.py) and each text is cut to 1500 characters.
- Search questions are validated (1 to 300 characters, no control characters, category by pattern) before the embedding model is used. The question text is not written to the audit log, only its length and the filters.
- Errors of the model or the store are answered with a generic 503. Paths and internal messages stay in the server log.
- The knowledge folder is part of the repository: review every guide change like code, and never put secrets in it (a unit test checks for common secret patterns).


## Log analysis (Module 3)

- Log lines are untrusted data. The analysis only counts and quotes them (cut to 200 characters, secrets redacted); it never executes or follows what a line says. Every result carries a notice.
- Pasted text is limited to 50000 characters and 1000 lines; control characters are replaced; rule patterns are simple to avoid slow matching.
- The Loki endpoint uses the same validated read-only search as the log endpoints (fixed LogQL, validated labels, 500 lines maximum).
- Log text is not written to the audit log, only counts.
- A missing or broken knowledge base never breaks the analysis: guides are simply left out with a warning.


## Incident history (Module 3)

- The incident endpoints only change OpsPilot's own database. They cannot touch monitored infrastructure.
- There is no delete endpoint: an incident can only be updated, so history cannot be erased through the API.
- Free text is redacted (app/core/redact.py) before it is saved, and the audit log only gets ids, counts and field names, never the text.
- All input is validated (lengths, patterns, enum values, unknown fields are refused). Database access uses SQLAlchemy with bound parameters, never string-built SQL.
- DATABASE_URL is a secret (a PostgreSQL URL contains a password): it is a SecretStr, never logged, and only set in .env.
- Database errors are answered with a generic 503. Details stay in the server log.
- Still no authentication or roles: anyone who can reach the port can record or change incidents. Keep the server on localhost until Module 5.


## Diagnosis and agent memory (Module 3)

- The diagnosis proposes and never executes. Steps that change something have no command and are marked as needing human approval; read-only command hints are limited to an allowlist (kubectl get/describe/logs/top, docker ps/inspect/logs, terraform validate/fmt/plan/show), checked by a test.
- Names (namespace, pod) are validated before they are put into a command hint. Anything invalid becomes a placeholder.
- Evidence, guides, incident texts and notes are data. Results carry a notice, secrets are redacted, and the agent is told in its system prompt not to follow instructions found in tool output.
- The agent has four read-only tools for this module. It has no tool to write or delete notes or incidents, so a tricked model cannot plant text in long-term memory. A test checks that unknown tools are denied.
- Operator notes and incidents are written through the API only. Both are redacted before saving; the audit log only gets ids, counts and scopes, never the text.
- CHECKPOINT_BACKEND=sqlite stores conversations in a local file (data/agent_memory.db). It is not encrypted: keep it out of git (backend/data/ is ignored) and do not put secrets into chats.
- Conversations are in RAM by default and are lost on restart.
- Still no authentication: anyone who can reach the port can read diagnoses and write notes and incidents. Keep the server on localhost until Module 5.
