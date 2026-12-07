# Controlled executor: setup and first use

The executor is the only part of OpsPilot that can change a cluster. It is OFF until you switch it on, it has its own
kubeconfig that can do only two things (get and patch Deployments in the namespace `demo`), and it runs only an approved,
allowlisted change, once, after a server-side dry run.

## 1. Create the write account (once)

```powershell
cd C:\projects\opspilot-ai
.\scripts\make-executor-kubeconfig.ps1
```

The script applies `k8s/30-opspilot-executor-rbac.yaml`, writes `secrets\kubeconfig-opspilot-executor.yaml` and prints what
the account may do. The first two answers must be `yes` (patch and get deployments in demo), all the others `no`.

## 2. Switch the executor on

Add to `backend\.env` (one line each; the key of EXECUTOR_KUBECONFIGS is the CLUSTER ID of the registry):

```
EXECUTOR_ENABLED=true
EXECUTOR_KUBECONFIGS={"kind-local": "C:/projects/opspilot-ai/secrets/kubeconfig-opspilot-executor.yaml"}
EXECUTOR_ALLOWED_NAMESPACES=["demo"]
EXECUTOR_COOLDOWN_SECONDS=300
```

Restart the API. To switch it off again set EXECUTOR_ENABLED=false (or remove the line) and restart.

## 3. The flow

1. `POST /api/v1/incidents/{id}/approvals` asks for a rollout restart of one Deployment.
2. A person approves it: `POST /api/v1/approvals/{id}/approve`.
3. `POST /api/v1/approvals/{id}/dry-run` checks everything and lets the cluster validate the change. Nothing is changed.
4. `POST /api/v1/approvals/{id}/execute` makes the change, once. The body of 3 and 4 is
   `{"executed_by": "<name>", "confirm_deployment": "<the Deployment name again>"}`.
5. `GET /api/v1/executions` shows every attempt, also the refused ones.

## 4. Why a request can be refused (the code is in the answer)

executor_disabled, confirmation_mismatch, approval_pending / approval_rejected / approval_expired / approval_used,
action_not_allowed, namespace_protected, namespace_not_allowed, application_changed, cooldown, cluster_not_writable,
deployment_not_found, writer_forbidden, deployment_paused, approval_spent. A dry run that the cluster rejects
(dry_run_failed) does not spend the approval. A change that fails after the approval was spent (apply_failed) needs a new request.