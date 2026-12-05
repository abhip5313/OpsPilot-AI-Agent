---
title: Kubernetes Pod stuck in Pending (FailedScheduling)
---

# Kubernetes Pod stuck in Pending (FailedScheduling)

A Pending pod was accepted by the cluster but the scheduler could not place it on any node, or one of its volumes is not ready.

## Symptoms

- `kubectl get pods` shows STATUS Pending for a long time, and no node is assigned.
- Events: "FailedScheduling", for example "0/3 nodes are available: Insufficient cpu".

## Likely causes

- Insufficient cpu or memory: the pod requests more than any node has free.
- Taints on the nodes that the pod does not tolerate.
- nodeSelector or node affinity that matches no node.
- A PersistentVolumeClaim that is Pending or bound in another zone.
- A ResourceQuota or LimitRange in the namespace that blocks the pod.
- All nodes are NotReady or cordoned.

## How to check

Read-only commands:

```
kubectl describe pod <pod> -n <namespace>
kubectl get nodes
kubectl describe node <node>
kubectl get pvc -n <namespace>
kubectl describe resourcequota -n <namespace>
```

- The FailedScheduling message lists how many nodes failed for each reason.
- Compare the pod requests with "Allocatable" and "Allocated resources" of the nodes.

## How to fix

- Lower the resource requests, scale down other workloads, or add node capacity.
- Add a toleration, or fix the nodeSelector or affinity.
- Fix the PVC: check that the StorageClass exists and a volume can be created.
- Raise the quota if it is the reason.

## Safety

Cordoning, draining or deleting nodes, and scaling workloads are sensitive actions and need explicit human approval. Describing nodes and pods is read-only.