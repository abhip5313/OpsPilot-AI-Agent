---
title: Docker container is unhealthy (HEALTHCHECK failing)
---

# Docker container is unhealthy (HEALTHCHECK failing)

A container with a HEALTHCHECK has a health status: starting, healthy or unhealthy. Unhealthy means the check command failed several times in a row. Docker itself does not restart an unhealthy container; an orchestrator or a script must react.

## Symptoms

- `docker ps` shows "(unhealthy)" next to the status.
- The application may still run, but the check fails.

## Likely causes

- The check command is missing in the image (for example `curl` or `wget` is not installed).
- Wrong port or path in the check, or the application listens on another interface.
- The application is slow to start and `--start-period` is too short.
- The application is overloaded, or a dependency (database) is down so the health endpoint fails.
- The check timeout is too short.

## How to check

Read-only commands:

```
docker ps --format "table {{.Names}}\t{{.Status}}"
docker inspect --format "{{json .State.Health}}" <container>
docker logs --tail 100 <container>
```

- `State.Health.Log` holds the last check results: exit code and output of the check command.
- Exit code 1 from the check means "unhealthy", 127 means the check command was not found.

## How to fix

- Use a check command that exists in the image, or install it in the Dockerfile.
- Correct the port, path and host (use 127.0.0.1 inside the container).
- Add or raise `--start-period`, `--timeout` and `--retries`.
- Fix the application or its dependency if the endpoint is really failing.

## Safety

Restarting or recreating a container is a sensitive action and needs explicit human approval. Inspecting health and reading logs is read-only.