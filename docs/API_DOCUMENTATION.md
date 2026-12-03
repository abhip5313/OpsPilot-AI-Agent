# API Documentation

Base URL (local): http://127.0.0.1:8000
Interactive docs: http://127.0.0.1:8000/docs

There is no authentication yet (planned for Module 5). Run the server on
127.0.0.1 only.

## GET /health

Liveness: the process is running.

Response 200:

    { "status": "ok", "app": "OpsPilot AI", "environment": "development" }

## GET /health/ready

Readiness: the LLM backend is usable.

Response 200 when Ollama is reachable and the configured model is installed:

    { "ready": true, "llm_provider": "ollama",
      "ollama": { "reachable": true, "model_available": true,
                  "available_models": ["llama3.2:3b"], "error": null } }

Response 503 with "ready": false when Ollama is down or the model is missing.

## POST /api/v1/chat

Send a message to the agent.

Request body:

    { "message": "Why is demo-api restarting?", "thread_id": "optional-id" }

- message: 1 to 4000 characters (leading and trailing spaces are trimmed)
- thread_id: optional; letters, digits, underscore, hyphen, up to 64 characters.
  Omit it to start a new conversation, reuse it to continue one.

Response 200:

    { "thread_id": "3f0c...", "reply": "...", "tools_used": ["get_pod_status", "get_recent_logs"] }

Errors:

- 422: invalid input (blank message, bad thread_id)
- 502: the language model failed or is unavailable (details are not exposed)

## PowerShell example

    $body = @{ message = "Why is demo-api restarting?" } | ConvertTo-Json
    $r = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/chat -ContentType "application/json" -Body $body -TimeoutSec 180
    $r

## Sample applications (until Module 2)

demo-api (crash looping, OOMKilled) and demo-web (healthy).


## Docker endpoints (read-only)

    GET /api/v1/docker/containers?all=false
    GET /api/v1/docker/containers/{name}
    GET /api/v1/docker/containers/{name}/logs?tail=100     (tail 1-500, secrets redacted)
    GET /api/v1/docker/containers/{name}/stats

- A container with the label opspilot.application=<application_id> is linked to that application.
- 404: unknown container. 422: invalid name or tail. 503: Docker is not available.


## Kubernetes endpoints (read-only)

    GET /api/v1/k8s/namespaces
    GET /api/v1/k8s/pods?namespace=&application=
    GET /api/v1/k8s/namespaces/{namespace}/pods/{pod}
    GET /api/v1/k8s/namespaces/{namespace}/pods/{pod}/logs?tail=100&previous=false&container=
    GET /api/v1/k8s/deployments?namespace=
    GET /api/v1/k8s/namespaces/{namespace}/events?object=&limit=50

- Uses the kubeconfig in KUBE_CONFIG_PATH (the read-only opspilot-reader account).
- Logs, container messages and events are redacted for secrets.
- 400: rejected by Kubernetes (for example no previous logs). 404: not found. 422: invalid input.
  502: Kubernetes denied the request (RBAC). 503: cluster not available.


## Metrics endpoints (read-only, Prometheus)

    GET /api/v1/metrics/targets
    GET /api/v1/metrics/snapshot?namespace=demo

- Needs PROMETHEUS_URL (default http://127.0.0.1:9090; open the kubectl port-forward to svc/prometheus first).
- targets: every scrape target with health (up / down) and last error.
- snapshot: per container restarts, waiting reason, last termination reason (OOMKilled), memory, memory limit
  and CPU; per deployment desired / available replicas; plus findings (plain sentences built by fixed rules)
  and warnings (queries that failed, so a partial snapshot is visible).
- There is no endpoint that accepts free-form PromQL: queries are fixed templates, only the namespace varies.
- 422: invalid or missing namespace. 502: Prometheus rejected a query. 503: Prometheus is not available.


## Log endpoints (read-only, Loki)

    GET /api/v1/logs/search?namespace=demo&application=&pod=&container=&contains=&since_minutes=15&limit=100
    GET /api/v1/logs/applications

- Needs LOKI_URL (default http://127.0.0.1:3100; open the kubectl port-forward to svc/loki first).
- search: namespace is required. since_minutes 1-2880, limit 1-500. Entries are sorted oldest first,
  secrets are redacted, lines are cut to 1000 characters. The response includes the LogQL that was run.
- contains is a case-sensitive text filter (1-100 characters, no control characters).
- There is no endpoint that accepts free-form LogQL: only the validated parts above can vary.
- 422: invalid input. 502: Loki rejected the query. 503: Loki is not available.


## Kubernetes event endpoint (read-only, Loki)

    GET /api/v1/logs/events?namespace=demo&application=&pod=&contains=&warnings_only=false&since_minutes=60&limit=100

- Same LOKI_URL as the log endpoints. Events are written to Loki by Grafana Alloy; only namespace is a label,
  so application and pod are text filters on the event line (the pod or deployment name is part of it).
- Each event is parsed into object_name, kind, reason (BackOff, Pulling, ...), event_type (Normal / Warning),
  count (how often Kubernetes saw it) and message (redacted, cut to 300 characters). Sorted oldest first.
- warnings_only=true keeps only type=Warning events. The response has count and warning_count and the LogQL that ran.
- application matches as a substring: demo-api also matches events of demo-api-v2.
- 422: invalid input. 502: Loki rejected the query. 503: Loki is not available.


## Evidence endpoint (read-only)

    GET /api/v1/evidence/bundle?namespace=demo&application=demo-api&since_minutes=30

- Needs the Kubernetes reader, PROMETHEUS_URL and LOKI_URL (open both kubectl port-forwards first).
- One call collects four sources for one application: pods (Kubernetes), metrics (Prometheus, only containers
  and deployments of that application), events and logs (Loki). since_minutes 1-2880 (default 30).
- findings are plain sentences built by fixed rules and tagged with their source (kubernetes:, metrics:, events:, logs:).
- A source that cannot be read is null and listed in warnings; available_sources names the ones that worked.
- Matching by name: pods and deployments belong to the application if they are named application or application-suffix.
- 422: invalid input. 503: no source at all is available.


## CI/CD endpoints (read-only, GitHub Actions)

    GET /api/v1/cicd/applications/{application_id}/runs?branch=&status=&limit=20
    GET /api/v1/cicd/applications/{application_id}/runs/{run_id}/jobs

- The repository comes from the application registry (never from the caller), so only registered repositories can be read.
- Public repositories need no token (60 requests per hour). For private repositories set GITHUB_TOKEN to a
  fine-grained token with only "Actions: Read-only". GITHUB_API_URL and GITHUB_TIMEOUT_SECONDS are optional.
- runs: limit 1-50, status one of completed, in_progress, queued, success, failure, cancelled, timed_out.
  Runs are newest first. latest_by_workflow holds the newest run of each workflow. findings are rule-based
  sentences tagged ci: (failed or cancelled latest run, running workflow, count of failed runs).
- jobs: every job of the run with failed_steps; findings name the failed job and step. Full job logs are not read yet.
- 404: application not registered, or repository / run not found. 422: invalid input.
  429: GitHub rate limit. 502: GitHub denied or rejected the request. 503: GitHub is not available.
