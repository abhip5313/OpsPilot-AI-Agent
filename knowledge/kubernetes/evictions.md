---
title: Kubernetes pod evictions and node pressure
---

# Kubernetes pod evictions and node pressure

When a node runs low on memory, disk or process ids, the kubelet evicts pods to protect the node. An evicted pod is stopped and is not restarted on that node.

## Symptoms

- Pod STATUS is Evicted (phase Failed), often many of them for one Deployment.
- Event or status message: "The node was low on resource: memory" or "...: ephemeral-storage".
- Node conditions show MemoryPressure, DiskPressure or PIDPressure as True.

## Likely causes

- Node memory is full because pods use more than they request (BestEffort and Burstable pods are evicted first).
- Node disk is full: container logs, images, emptyDir volumes or pod writable layers grow.
- Pods have no `requests` and no `ephemeral-storage` limits, so the scheduler overcommits the node.
- A noisy pod writes huge log files.

## How to check

Read-only commands:

```
kubectl get pods -n <namespace> --field-selector=status.phase=Failed
kubectl describe pod <evicted-pod> -n <namespace>
kubectl describe node <node>
kubectl top node
```

- In `describe node`, read Conditions, and Allocated resources against Allocatable.
- Prometheus: node memory available and node filesystem available.

## How to fix

- Set realistic `requests` and `limits` (including `ephemeral-storage`) on every container.
- Find and stop the pod that fills the disk, rotate or reduce its logs.
- Add node capacity or spread pods over more nodes.
- Evicted pods are only leftovers. After the cause is fixed they can be cleaned up.

## Safety

Deleting evicted pods, draining nodes or changing resource settings needs explicit human approval. Reading status, conditions and metrics is read-only.