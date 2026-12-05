---
title: Kubernetes ImagePullBackOff and ErrImagePull
---

# Kubernetes ImagePullBackOff and ErrImagePull

Kubernetes cannot download the container image. ErrImagePull is the first failure, ImagePullBackOff is the waiting period before the next try.

## Symptoms

- Pod STATUS shows ErrImagePull or ImagePullBackOff, and the container never starts.
- Events: "Failed to pull image", "manifest unknown", "pull access denied", "repository does not exist", "toomanyrequests".

## Likely causes

- Typo in the image name or the tag, or the tag does not exist (manifest unknown).
- Private registry without credentials: no `imagePullSecrets`, or the secret is wrong or expired.
- Registry rate limit (for example Docker Hub anonymous pulls: toomanyrequests).
- No network or DNS from the node to the registry.
- Local kind or Minikube cluster: the image exists only on your machine and was never loaded into the cluster.
- `imagePullPolicy: Always` with a registry that is down.

## How to check

Read-only commands:

```
kubectl describe pod <pod> -n <namespace>
kubectl get pod <pod> -n <namespace> -o jsonpath="{.spec.containers[*].image}"
kubectl get events -n <namespace> --sort-by=.lastTimestamp
```

- Read the exact error text in the Events section: it separates "not found" from "denied" from "rate limit".
- Check that the image and tag really exist in the registry.

## How to fix

- Correct the image name or tag in the Deployment. Needs approval.
- Private registry: create a docker-registry Secret and reference it in `imagePullSecrets`.
- kind cluster: load the local image with `kind load docker-image <image> --name <cluster>`, and use a specific tag instead of `latest`.
- Rate limit: log in to the registry, or use a mirror.

## Safety

Never print registry passwords or tokens in logs or chat. Changing a Deployment or creating a Secret needs explicit human approval.