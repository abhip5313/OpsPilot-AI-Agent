---
title: Kubernetes liveness, readiness and startup probe failures
---

# Kubernetes liveness, readiness and startup probe failures

Probes let Kubernetes check a container. A failing probe has a different effect for each type, so first find out which probe fails.

## Symptoms

- Events: "Liveness probe failed", "Readiness probe failed" or "Startup probe failed", with a reason such as "connection refused", "timeout" or "HTTP probe failed with statuscode: 500".
- Liveness failures: the container is restarted again and again (RESTARTS grows).
- Readiness failures: the pod is Running but 0/1 Ready, and it receives no traffic.

## Likely causes

- The application needs more time to start than the probe allows (initialDelaySeconds or failureThreshold too small).
- Wrong path, wrong port or wrong scheme (HTTP or HTTPS) in the probe.
- The health endpoint checks a dependency (database) and fails when that dependency is down.
- timeoutSeconds is too short for a busy application or a CPU-throttled container.
- The application listens only on 127.0.0.1 instead of 0.0.0.0.

## How to check

Read-only commands:

```
kubectl describe pod <pod> -n <namespace>
kubectl logs <pod> -n <namespace> --previous
kubectl get endpoints <service> -n <namespace>
```

- Find the probe definition in `describe` (path, port, delay, period, timeout, threshold).
- An empty endpoints list means no pod is Ready, so the readiness probe is failing.

## How to fix

- Add a startupProbe for slow starts. It disables liveness and readiness until it succeeds.
- Fix the path and port, and make the application listen on 0.0.0.0.
- Raise timeoutSeconds and failureThreshold, but keep periodSeconds reasonable.
- Keep the liveness endpoint simple: it should not depend on the database.

## Safety

Editing probes changes a Deployment and needs explicit human approval. Do not remove a liveness probe just to stop restarts without understanding why it fails.