---
title: Terraform state lock error
---

# Terraform state lock error

Terraform locks the state while it plans or applies, so two runs cannot change the same infrastructure at the same time. "Error acquiring the state lock" means a lock already exists.

## Symptoms

- `terraform plan` or `apply` stops with "Error acquiring the state lock".
- The message shows a Lock Info block: ID, Path, Operation, Who, Version, Created.

## Likely causes

- Another person or a CI job is running Terraform right now (a normal, valid lock).
- An earlier run crashed or was cancelled and left the lock behind (a stale lock).
- A CI job was killed by a timeout in the middle of an apply.
- With a remote backend: a network problem while releasing the lock.

## How to check

- Read the Lock Info: who created the lock, from which machine, and when.
- Check whether that CI job or person is still running Terraform. If it is, wait.
- For a local backend the lock is the file `.terraform.tfstate.lock.info`.
- Use `-lock-timeout=5m` so a command waits for a short lock instead of failing at once.

## How to fix

- If the lock is valid, wait until the other run has finished.
- Only if you are sure that no run is active, release the stale lock with `terraform force-unlock <LOCK_ID>`.
- After an interrupted apply, run `terraform plan` to see what state the infrastructure is in.

## Safety

`terraform force-unlock` is dangerous: if a run is still active, two runs can corrupt the state. It needs explicit human approval after the owner of the lock is confirmed. Never use `-lock=false` for apply. OpsPilot must not run it automatically.