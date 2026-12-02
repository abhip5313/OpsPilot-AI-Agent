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
        memory/          (reserved for Module 3)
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

- Module 2: real GitHub, Docker, Kubernetes, Prometheus and Loki clients; Redis event pipeline
- Module 3: ChromaDB RAG, persistent memory, log analysis
- Module 4: application registry, incidents, RCA, approvals, controlled remediation
- Module 5: React dashboard, authentication, RBAC, Docker Compose, CI/CD
