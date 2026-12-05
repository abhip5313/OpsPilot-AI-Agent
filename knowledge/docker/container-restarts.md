---
title: Docker container keeps restarting (restart policy)
---

# Docker container keeps restarting (restart policy)

A container that restarts again and again has a restart policy and a process that keeps ending. The policy only hides the failure: the cause is why the main process exits.

## Symptoms

- `docker ps` shows "Restarting (1) 5 seconds ago" or an uptime that is always a few seconds.
- RestartCount keeps growing.

## Likely causes

- The application crashes at startup (configuration, missing environment variable, database not reachable).
- Out of memory: exit code 137 and OOMKilled true.
- The main process finishes immediately (a script that ends, or a command that runs in the background and exits).
- Wrong ENTRYPOINT or CMD (exit 126 or 127).
- A restart policy of `always` or `unless-stopped` on a container that is meant to run once.

## Restart policies

- `no`: never restart (default).
- `on-failure[:N]`: restart only after a non-zero exit, optionally at most N times.
- `always`: restart whatever the exit code, also after a Docker daemon restart.
- `unless-stopped`: like always, but not after a manual stop.

## How to check

Read-only commands:

```
docker inspect --format "{{.RestartCount}} {{.State.ExitCode}} {{.State.OOMKilled}} {{.HostConfig.RestartPolicy.Name}}" <container>
docker logs --tail 100 <container>
docker events --since 10m --filter container=<container>
```

## How to fix

- Fix the reason shown in the last logs or by the exit code.
- Raise the memory limit if OOMKilled is true.
- Use `on-failure:3` instead of `always` while debugging so the failure becomes visible.

## Safety

Changing a restart policy, stopping or recreating a container needs explicit human approval.