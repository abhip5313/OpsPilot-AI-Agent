---
title: Kubernetes CrashLoopBackOff
---

# Kubernetes CrashLoopBackOff

CrashLoopBackOff means a container starts, exits, and Kubernetes keeps restarting it with a growing delay (10s, 20s, 40s ... up to 5 minutes). It is a symptom, not a cause: the real reason is in the exit code and the logs.

## Symptoms

- `kubectl get pods` shows STATUS CrashLoopBackOff and a RESTARTS number that keeps growing.
- Events contain "Back-off restarting failed container".
- The pod is never Ready, or it is Ready only for a few seconds.

## Likely causes

- The application crashes at startup: exception, missing configuration, wrong environment variable, cannot reach the database.
- Exit code 137: the container was killed, often OOMKilled (see the OOMKilled guide).
- Exit code 1: the application itself reported an error. Exit code 139: segmentation fault.
- Exit code 126 or 127: the command or entrypoint is not executable or not found (typo in `command` or `args`).
- A liveness probe keeps failing and Kubernetes restarts a healthy but slow application.
- A missing Secret or ConfigMap key, or a volume that cannot be mounted.

## How to check

Read-only commands:

```
kubectl get pod <pod> -n <namespace> -o wide
kubectl describe pod <pod> -n <namespace>
kubectl logs <pod> -n <namespace> --previous
kubectl get events -n <namespace> --sort-by=.lastTimestamp
```

- In `describe`, look at Last State: Terminated, its Reason and Exit Code.
- Use `--previous` to read the logs of the crashed container, not the new one that has just started.
- If the pod has several containers, add `-c <container>`.

## How to fix

- Fix the cause shown in the previous logs: configuration, command, dependency or code.
- Exit code 137 with reason OOMKilled: raise the memory limit or reduce memory use.
- Liveness probe kills a slow start: add a startupProbe or a longer initialDelaySeconds.
- After the fix is deployed, the pod leaves the back-off by itself on the next restart.

## Safety

Rolling back, restarting or changing a Deployment is a sensitive action and needs explicit human approval. Reading logs, events and pod status is read-only and always allowed.