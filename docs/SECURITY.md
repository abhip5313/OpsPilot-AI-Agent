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
