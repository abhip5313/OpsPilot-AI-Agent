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
