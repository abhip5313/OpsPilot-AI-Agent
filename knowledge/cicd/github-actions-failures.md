---
title: GitHub Actions workflow failures
---

# GitHub Actions workflow failures

A workflow run has jobs, and each job has steps. Always start with the failed job and the first failed step: later errors are often only consequences.

## Symptoms

- The run shows a red cross, conclusion "failure", "cancelled" or "timed_out".
- No run appears at all after a push: the workflow file may be invalid or the trigger does not match.

## Likely causes

- The workflow file has a YAML or expression error, so the run does not start or fails immediately.
- A test, lint or build step fails: read the step log, the error is near the end of that step.
- Missing or wrong secret. Secrets are not passed to workflows triggered by pull requests from forks.
- Not enough permissions: the default GITHUB_TOKEN is read-only for some actions. Set `permissions:` in the workflow.
- Version mismatch: wrong Node, Python or Java version in the setup step, or a dependency that was updated.
- A cache problem, a timeout (default 360 minutes per job), or a full runner disk.
- Docker build or push fails: wrong registry login, wrong image name, or rate limit.
- A flaky test that passes when the job is re-run.

## How to check

- Open the failed run, then the failed job, then expand the first red step.
- With the API: list the runs of the repository, then the jobs of one run, and read the failed step names.
- Compare with the last green run: which commit, which workflow file change, which dependency version changed.
- Re-run with debug logging by setting the secret or variable `ACTIONS_STEP_DEBUG` to true.

## How to fix

- Fix the code, the test or the workflow file and push again.
- Pin tool versions and use lock files for dependencies.
- Add `permissions:` with the least access that the job needs.
- Re-running failed jobs is safe for flaky tests, but needs approval when it triggers a deployment.

## Safety

Never print secrets in workflow logs. A deployment job, a rollback or editing secrets needs explicit human approval. Reading run and job status is read-only.