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
- Dependency and image scanning: Trivy runs in CI (Step 52) and locally (Step 53); no scheduled scan yet.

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


## Registry and clusters (Module 4)

- The registry stores only the NAME of a kubeconfig (credentials_ref). Paths to kubeconfig files exist only in backend/.env (KUBE_CONFIGS), which is git-ignored. A credentials_ref is validated as a short name, so a path or a secret cannot be put into the registry through the API.
- Events are attributed to an application only if it is registered and active. An application that is set inactive stops producing events; nothing is deleted.
- Every cluster uses a read-only kubeconfig. The registry API changes only OpsPilot's own database, never a cluster.
- There is still no authentication on the registry API: anyone who can reach the port can register an application. Keep the server on localhost until Module 5.


## Root cause analysis (Module 4)

- The analysis only reads (pods, events, metrics, logs). It uses the read-only kubeconfig of the cluster of the application. It cannot change anything.
- Evidence lines and the diagnosis are redacted (passwords, tokens, keys) before they are saved, and they are data, never instructions: the analysis is rule based and no text from a cluster is given to an LLM to decide what to do.
- A root cause written by a person is never replaced by the automatic analysis. Every analysis is kept, also a failed one, so the history can be audited.


## Alerts (Module 4)

- The webhook is the only thing in OpsPilot that sends data out on its own. It sends to ONE URL that the operator sets in ALERT_WEBHOOK_URL. No event, incident or API request can choose or change the address, so it cannot be used to reach other servers.
- The URL is a secret (Slack and Discord URLs contain a token): it is a SecretStr, it is never logged, never put in an error message and never returned by the API. Redirects are not followed. Only http:// and https:// are accepted.
- The alert text is made of the incident title and summary, which come from sanitized fields (see detection.py), and it is redacted again before it is saved and before it is sent.
- Acknowledging an alert only changes OpsPilot's own record. It is audited (alert_acknowledged).
- A failed channel never hides an alert: it is saved in the database and marked failed.


## Approvals and audit log (Module 4)

- Nothing changes in a cluster without an approval. Asking, approving and rejecting only write to OpsPilot's own database. The only code that may act on an approval is the controlled executor (Step 41): allowlisted actions only, once (mark_used is atomic), within the validity time, after a dry run.
- A request cannot choose its target namespace or cluster: they come from the incident and the registry. The Deployment name is checked against the Kubernetes name rules. Unknown fields and unknown action types are refused.
- A decision is one conditional UPDATE (only while the request is pending and not expired). A second decision, a decision after the expiry and a decision about an unknown request are refused and audited.
- Every approval event is written to the audit table in the same transaction as the change. Other audit records are copied to the database by a handler that never fails a request. Records are redacted and limited in size before they are kept. The audit code only adds and reads: protect the database itself (a separate database user without UPDATE and DELETE on audit_log) in production.
- There is no authentication yet (Module 5). decided_by and requested_by are names that the caller gives: they are recorded but they are not proof of identity, and one person can use two names. Keep the server on localhost until Module 5 adds login and roles (who may approve what).


## Controlled executor (Module 4)

- It is the only code that can change a cluster, it is OFF by default, and it can do one thing: a rollout restart of one Deployment. There is no shell, no command string and no free-form action: the cluster call is one fixed patch of one annotation. The LLM and the agent tools cannot reach it: the executor is only called by two API endpoints, after a person approved.
- Defence in depth: (1) the approval (a person decided, once, within the validity time); (2) the allowlist of actions and the namespace rules (protected namespaces are never changed); (3) the registry (the application must still be active in the same cluster and namespace); (4) its own write kubeconfig, found by cluster id, with no fallback; (5) a cluster-side Role that allows only get and patch on Deployments in the listed namespaces: even a bug in OpsPilot cannot delete, create, read Secrets or touch other namespaces; (6) a server-side dry run before every change; (7) a cooldown against restart loops; (8) the Deployment name must be typed again.
- A change is made at most once: the approval is spent (an atomic UPDATE) before the change is sent. A second or a simultaneous request is refused. Only one execution runs at a time.
- Every attempt, also a refusal, is saved with its audit record in the same transaction. Error messages never contain the kubeconfig, the token or the server address.
- The kubeconfig and its token are secrets: they are in the git-ignored folder secrets/ and only their path is in backend/.env. The token is long-lived (local development): use a short-lived token and rotate it in production.
- There is no authentication yet (Module 5): executed_by is a name that the caller gives. Keep the server on localhost and EXECUTOR_ENABLED=false unless you are testing.

## Verification and report (Step 42)

- The verification can only READ. It uses the read-only reader of the cluster, never the write kubeconfig of the executor, and it has no way to change anything in the cluster.
- Only an execution with mode execute and status succeeded can be verified, so nobody can use the endpoint to probe clusters or Deployments that were never changed by an approval.
- The waiting time is limited on the server (VERIFY_MAX_WAIT_SECONDS): a caller cannot hold a request open for long.
- Every verification is saved with its audit record in the same transaction. When it resolves an incident, an audit record incident_resolved_by_verification is written too. A resolution written by a person is never replaced.
- The report is built from stored facts only. Secrets are redacted again when it is rendered, and stored text is put on one line so it cannot add headings or lists to the Markdown.
- verified_by is a name that the caller gives (no login before Module 5).

## Login and roles (Module 5, Step 45)

- AUTH_ENABLED=true: every API call needs `Authorization: Bearer <token>`, except /health, /health/ready, /api/v1/auth/status, /api/v1/auth/login and the GitHub webhook (it has its own signature). Default is false for local development; the worker logs a warning when the API is open.
- Passwords: scrypt with a random salt per password, constant-time compare, 12 to 128 characters, not the user name. Only the hash is stored. The same answer (401) for an unknown user, a wrong password and a disabled user, and the same time for each.
- Lock-out: AUTH_MAX_FAILURES failed logins of one user name lock that name for AUTH_LOCKOUT_SECONDS (429 and Retry-After). Known trade-off: someone can lock a known user name on purpose; the lock ends by itself. The counter is in memory (one API process).
- Tokens: JWT HS256 signed with AUTH_JWT_SECRET (32+ characters, checked at startup), expire after AUTH_TOKEN_MINUTES, only HS256 accepted, issuer and audience checked. The token carries only who the user is. The ROLE and the disabled flag are read from the database on every call, so disabling a user or lowering a role works at once. There is no logout list: a token ends at expiry or when the user is disabled.
- Roles (each includes the ones before): viewer reads; operator also uses chat, analysis, asks for approvals, verifies, acknowledges alerts, writes notes and reads the audit log; approver also approves, rejects, dry-runs and executes; admin also manages users, clusters and applications. The table is in app/auth/policy.py. A call that no rule names needs admin (deny by default), and a test fails if a new endpoint is not named.
- Identity: with login on, the name in decided_by, requested_by, executed_by and verified_by is replaced by the logged-in user. The person who asked for a change can not approve it (four eyes) unless AUTH_ALLOW_SELF_APPROVAL=true.
- The last active administrator can not be disabled or lowered.
- Audit: auth_login_succeeded, auth_login_failed, auth_login_locked, auth_denied, user_created, user_updated, auth_password_changed. Passwords and tokens are never logged; a user name is logged only if it looks like one.
- Known limits: the token is kept by the browser (the dashboard will keep it in memory, not in local storage); no refresh token, no multi-factor, no single sign-on; use HTTPS in front of the API when it is not on localhost (Step 55).

## Dashboard stream and CORS (Step 46)

- CORS lists exact origins only (a `*`, a path or a trailing slash stops the start). Credentials are off: the login is a Bearer token in a header, not a cookie, so another site cannot ride on a logged-in browser.
- The stream needs the same login as every other read. The token is never in the URL (URLs are logged and kept in the browser history).
- A stream is limited in time (DASHBOARD_STREAM_MAX_SECONDS) and in number (DASHBOARD_STREAM_MAX_CLIENTS), and the user is checked again on every look, so a disabled user or an expired token loses the stream within one poll.
- The dashboard endpoints show nothing that a viewer could not read through the existing read endpoints. The audit log stays operator only and is not part of the overview.

## Security findings (Step 53)

- The Trivy findings are read-only data: the API reads JSON files from one folder and never starts a scan, so the Security page can not be used to run anything.
- Role: operator and above (a viewer sees the alerts but not the scan findings), because the list shows which packages of your system are vulnerable.
- A secret that Trivy finds is shown by rule, file and line only. The fields that hold the matched text are never read, and every text of a report is cut, cleaned of control characters and redacted again.
- The folder is not trusted either: only plain *.json files directly in it are read (no links, no sub-folders, no names with paths), a file over SECURITY_MAX_REPORT_MB is skipped, and a broken file is listed with a short reason that never contains its content. The report parameter of the API must be a plain file name.
- scripts/scan-local.ps1 mounts a temporary copy of the files that Git knows (read-only), never the project folder, so .env, deploy.env and secrets are not given to the container. Images are scanned from a file made with docker save: the Docker socket is not shared.
- The Trivy version is pinned (0.70.0, the one used by trivy-action v0.36.0). Trivy 0.69.4 and the older tags of trivy-action were part of the March 2026 supply chain attack (GHSA-69fq-xp46-6x23); check the release page before you change the version.
- Known limits: no scan from the UI or on a schedule; no history of earlier scans; findings are not linked to applications or incidents; the reports of a CI run are kept by the workflow (Step 54) but are imported by hand.

## CI reports and the list of actions (Step 54)

- The pipeline uses three actions: actions/checkout, actions/upload-artifact and aquasecurity/trivy-action. Each one is pinned to a full commit SHA with a version comment. tests/unit/test_ci_workflow.py fails if another action is added, if one is referenced by a tag, if the workflow token gets more than read access, or if a gate stops failing the build. Adding an action is a decision: read its releases, pin the SHA, and add it to the list in the test.
- The JSON reports are saved before the gates and kept for 14 days. They contain more than the gates act on (MEDIUM findings too). Treat them like the findings list: private repository, operator role in OpsPilot.
- OpsPilot does not download artifacts from GitHub itself (that would need a GitHub token inside OpsPilot). A person downloads them and runs scripts/import-ci-reports.ps1, which accepts only plain *.json files with a safe name and a size under 20 MB.

## Login in Docker and HTTPS (Step 55)

- In the containers login is ON (deploy.env.example sets AUTH_ENABLED=true). The API refuses to start with login on and a JWT secret that is missing or too short. The secret and the first administrator password live only in deploy.env, which git ignores. Empty the bootstrap password after the first start.
- The ports are published on 127.0.0.1 only, and the traffic between your browser and the containers is plain HTTP. That is acceptable on your own computer, because it never leaves it. Do NOT publish these ports on a network or the internet as they are: the password and the token would travel in clear text.
- To use OpsPilot from another computer, put a reverse proxy with HTTPS in front (for example Caddy or nginx with a certificate), change CORS_ALLOWED_ORIGINS to the https address, rebuild the frontend with OPSPILOT_API_URL set to the https address, and keep the container ports on 127.0.0.1. Certificates and a public address are not part of this project.
- scripts/smoke-compose.ps1 only checks that the protection works (401 without a token, a wrong password is refused). It does not test every endpoint.
