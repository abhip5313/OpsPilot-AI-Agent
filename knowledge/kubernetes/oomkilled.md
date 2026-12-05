---
title: Kubernetes OOMKilled (exit code 137)
---

# Kubernetes OOMKilled (exit code 137)

OOMKilled means the container used more memory than its limit, so the Linux kernel killed it. The exit code is 137 (128 + signal 9). Often the pod then shows CrashLoopBackOff.

## Symptoms

- `describe pod` shows Last State: Terminated, Reason: OOMKilled, Exit Code: 137.
- Restarts happen after the memory grows, for example a few seconds or minutes after start.
- The application log ends abruptly without an error message, because the process was killed.

## Likely causes

- The memory limit is too low for the real workload.
- A memory leak: usage grows until the limit is reached.
- A burst: a large request, a big file or a big query is loaded into memory at once.
- A runtime that does not know the container limit (for example a JVM heap or a Node.js heap larger than the limit).
- Too many worker threads or processes inside one container.

## How to check

Read-only commands:

```
kubectl describe pod <pod> -n <namespace>
kubectl get pod <pod> -n <namespace> -o jsonpath="{.status.containerStatuses[*].lastState}"
kubectl top pod <pod> -n <namespace>
```

- Prometheus: `container_memory_working_set_bytes` against the limit, and `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}`.
- A graph that rises in a straight line points to a leak. A sudden jump points to a burst.

## How to fix

- Raise `resources.limits.memory` (and `requests.memory`) to fit the measured peak plus some margin. Needs approval.
- Fix the leak or reduce what is loaded into memory at once.
- Set the runtime memory options (JVM `-Xmx`, Node `--max-old-space-size`) below the container limit.
- Remember: the limit applies to the container, not to one process.

## Safety

Changing resource limits changes a Deployment and needs explicit human approval. Do not delete the pod to "clear" the problem: it will come back.