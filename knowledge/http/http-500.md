---
title: HTTP 500 Internal Server Error in an application
---

# HTTP 500 Internal Server Error in an application

HTTP 500 means the server received a valid request but failed while handling it, usually because of an unhandled exception. The browser only sees "500"; the reason is in the server log.

## Symptoms

- Responses with status 500 for one endpoint or for all endpoints.
- A sudden rise of the 5xx error rate, often right after a deployment.

## Likely causes

- An unhandled exception in the code: a bug, a null value, a bad input that was not validated.
- A dependency is down or slow: database connection refused, connection pool exhausted, timeout to another service.
- Wrong configuration after a deployment: missing environment variable, wrong secret, wrong database URL.
- A database migration did not run, or the schema does not match the code.
- Out of memory or out of disk space.
- Difference between status codes: 502 (bad gateway) and 504 (gateway timeout) come from a proxy that cannot reach the application, 503 means unavailable or overloaded, 500 comes from the application itself.

## How to check

- Read the application logs at the time of the first 500 and find the stack trace or error message.
- Compare the first 500 with the time of the last deployment or configuration change.
- Check the dependencies: database and other services reachable, connection pool usage.
- Check metrics: request rate, error rate, latency, memory and CPU.
- Reproduce with one request that fails, and note the request id if the application logs one.

## How to fix

- Fix the code or the input validation that raises the exception.
- Restore the dependency or fix the connection settings.
- If the errors started with a deployment, roll back to the last good version while the bug is fixed. Needs approval.
- Return a clear 4xx status for bad client input instead of a 500.

## Safety

Do not show stack traces or secrets to users. Rollbacks, restarts and configuration changes need explicit human approval. Reading logs and metrics is read-only.