# Architecture

## Goal

One central agent serves many applications. Applications are data (IDs and
metadata), not separate agents.

## Current components (Module 1)

    HTTP client
        |
    FastAPI (app/main.py, app/api/*)
        |
    run_agent_turn (app/agent/runner.py)
        |
    LangGraph agent (app/agent/graph.py)
        |-- assistant node ---> chat model (app/llm/factory.py -> Ollama)
        |-- tools node --------> allowlisted read-only tools (app/tools/read_only.py)
        |                         every call is validated and audited
        |
    Checkpointer (MemorySaver): conversation state per thread_id

## Agent graph

    START -> assistant --(tool calls?)--> tools -> assistant -> ... -> END
                 |
                 +--(no tool calls)--> END

- The assistant node calls the model with the system prompt plus the conversation.
- If the model asks for tools, the tools node runs each call. Unknown tools are
  denied, invalid arguments return an error message to the model.
- After max_tool_rounds (default 4) in one turn, the model is called without
  tools, so it must produce a final answer. This prevents endless tool loops.

## Folder layout

    backend/
      app/
        main.py          application factory and startup
        api/             routers: health.py, chat.py, deps.py
        schemas/         Pydantic request/response models
        core/            config.py, exceptions.py, audit.py
        llm/             factory.py (chat model), health.py (Ollama check)
        agent/           graph.py, state.py, prompts.py, runner.py, cli.py
        tools/           read_only.py, sample_data.py
        memory/          notes.py (operator notes: long-term memory)
      tests/
        unit/            fast tests with fake models
        integration/     tests that need a running Ollama
        fakes.py         fake chat models

## Design decisions

- Supervisor/workflow first: one graph; specialist agents only if needed later.
- The LLM can only act through tools. Tools are read-only for now.
- The LLM provider is chosen by configuration (LLM_PROVIDER).
- create_app() accepts a ready-made graph so tests run without a real model.
- Settings are validated at startup; secrets use SecretStr.

## Planned (later modules)

- Module 2: done (see Module 2 architecture below)
- Module 3: done (see Module 3 architecture below)
- Module 4: application registry, incidents, RCA, approvals, controlled remediation
- Module 5: React dashboard, authentication, RBAC, Docker Compose, CI/CD


## Module 2 architecture

    GitHub --webhook--> /api/v1/webhooks/github (HMAC signature) --+
    Docker collector (python -m app.collectors.docker_collector) --+--> OpsEvent --> EventSink (memory | Redis)
    Kubernetes collector (python -m app.collectors.k8s_collector) -+        |            dedup by dedup_key
                                                                            +--> worker (python -m app.worker):
                                                                                 retries with backoff, dead-letter list

    Read-only integrations (each: Protocol + real client + fake in tests)
      Docker      docker_reader      containers, health, restarts, OOMKilled, logs, stats
      Kubernetes  k8s_reader         namespaces, pods, deployments, events, logs (opspilot-reader ServiceAccount)
      Prometheus  prometheus_reader  fixed PromQL templates -> prometheus_snapshot (per-container evidence)
      Loki        loki_reader        query_range and label values
                  loki_logs          fixed LogQL template for logs
                  loki_events        fixed LogQL template for Kubernetes events, parsed from logfmt
      GitHub      github_reader      workflow runs and jobs (GET only)
                  github_ci          CI/CD status of a registered application

    Evidence (app/evidence/collector.py)
      pods + metrics + events + logs of ONE application --> EvidenceBundle
      rule-based findings tagged by source; a failed source becomes a warning, not an error

    Observability of OpsPilot itself (app/core/telemetry.py, opt-in)
      FastAPI requests + outgoing httpx calls + evidence spans --> OTLP/HTTP --> Jaeger

## Module 2 folder layout

    backend/app/
      api/            containers.py, k8s.py, metrics.py, logs.py, evidence.py, cicd.py, webhooks.py, events.py
      events/         models.py (OpsEvent), github.py, docker_events.py, k8s_events.py, identification.py, sink.py, worker.py
      collectors/     docker_collector.py, k8s_collector.py, streams.py
      integrations/   *_reader.py (clients), *_models.py, prometheus_snapshot.py, loki_logs.py, loki_events.py, github_ci.py
      evidence/       models.py, collector.py
      core/           config.py, exceptions.py, audit.py, redact.py, security.py, telemetry.py
    k8s/              demo workloads, read-only RBAC, monitoring/ (kube-state-metrics, Prometheus, Loki, Alloy)
    docker-compose.yml                  Redis
    docker-compose.observability.yml    Jaeger (optional)

## Module 2 design decisions

- Every external system sits behind a small Protocol. create_app() accepts a reader for each one, so tests never need a cluster.
- No free-form queries: PromQL and LogQL are fixed templates, only validated parts (namespace, application, pod, container,
  escaped text filter) can vary. GitHub repositories come from the application registry, never from the caller.
- Text that comes from outside (logs, events, GitHub names) is untrusted: cut to a safe length and secrets are redacted.
- A partial answer is never hidden: sources that failed are listed in warnings.
- The application registry is still sample data (app/tools/sample_data.py). Module 4 replaces it with a database.


## Module 3 architecture

    knowledge/*.md --ingest--> chunks --embeddings--> ChromaDB (data/chroma)
                                                          |
    pasted logs / Loki lines --> log analyzer (22 rules) -+--> guides (semantic search)
                                                          |
    Kubernetes + Prometheus + Loki --> evidence bundle ---+--> diagnosis engine
                                                          |        |-- ranked causes, evidence, confidence
    incident history (SQLAlchemy) <-- similar incidents --+        |-- plan: checks (read-only) + changes (approval)
    operator notes   (SQLAlchemy) <-- notes --------------+        `-- never executes anything
                                                          |
    FastAPI: /knowledge /analysis /incidents /diagnosis /memory
    Agent tools: search_knowledge, find_similar_incidents, run_diagnosis, recall_notes (read-only)

    backend/app/
      rag/        embeddings, loader, chunker, vector_store, ingest, search, service
      analysis/   signatures (rules), log_analyzer, guides, catalog (causes and plans), diagnosis, pipeline
      incidents/  models, store (SQLAlchemy)
      memory/     notes (operator notes)
      tools/      ops_tools (agent tools of Module 3)
      agent/      checkpoint (memory or SQLite conversations)

Design decisions:
- Rules before language models: every diagnosis line can be traced to a log line, a pod status, an event or a metric.
- One vocabulary: the ids of the log analysis rules name causes, guide queries and the problems of past incidents.
- Retrieved text, logs, incident texts and notes are data. They carry a notice and are never followed as instructions.
- The agent can read memory but not write it: notes are written by people only.
- Helpers fail on their own: a missing knowledge base, incident database or notes store only adds a warning.

## Concurrent event processing (Step 43)

    Redis queue --atomic move--> EventWorkerPool (N threads) --> IncidentEngine.handle
                                                                   |-- record event in incident (store lock, idempotent)
                                                                   '-- BackgroundRunner (bounded, key = incident id):
                                                                         alert first, then root cause analysis

- The event threads only classify and record, so they are fast. The slow work (webhook, cluster, Loki, Prometheus) runs in the background runner.
- A full runner makes the calling thread do the job: back pressure instead of dropping an alert.
- One worker process only. The queue is first in, first out (no fairness between applications yet).
