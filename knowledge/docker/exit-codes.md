---
title: Docker container exit codes
---

# Docker container exit codes

The exit code of a stopped container tells how the main process ended. Read it with `docker inspect --format "{{.State.ExitCode}} {{.State.OOMKilled}}" <container>` or in the `docker ps -a` status ("Exited (137)").

## Common exit codes

- 0: the process finished normally. For a long-running service this means it stopped by itself.
- 1: general application error. Read the logs.
- 2: wrong command line usage or a shell misuse.
- 125: the Docker daemon itself failed to run the container (bad option).
- 126: the command was found but cannot be executed (permission or wrong file type).
- 127: the command was not found (wrong entrypoint, missing binary, typo).

## Exit codes above 128

An exit code of 128 + N means the process was ended by signal N.

- 137 (128 + 9, SIGKILL): killed. Either out of memory (OOMKilled is true), or `docker kill`, or a stop that timed out.
- 139 (128 + 11, SIGSEGV): segmentation fault, a crash in native code.
- 143 (128 + 15, SIGTERM): stopped normally by `docker stop`. This is usually not an error.
- 130 (128 + 2, SIGINT): interrupted with Ctrl+C.

## How to check

- Check `State.OOMKilled`: true with exit code 137 means the memory limit was hit.
- Read `docker logs --tail 100 <container>` for the last messages before the exit.
- Exit 127 or 126: check ENTRYPOINT and CMD in the Dockerfile and that the file exists and is executable.
- Exit 137 without OOMKilled: something stopped the container (a person, a script or the stop timeout).

## Safety

Reading exit codes and logs is read-only. Starting, killing or removing containers needs explicit human approval.