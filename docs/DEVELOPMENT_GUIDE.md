# Development Guide

## Daily workflow

    Set-Location C:\projects\opspilot-ai\backend
    ..\.venv\Scripts\Activate.ps1
    python -m pytest -v -m "not integration"     # fast checks
    python -m pytest -v                          # everything (needs Ollama)

## Conventions

- Python with type hints on all functions
- Pydantic models for all external input and output
- Configuration only through app/core/config.py (never read os.environ elsewhere)
- No secrets in source code; use .env (git-ignored) and .env.example
- Custom errors live in app/core/exceptions.py
- Every security-relevant action calls audit_event()

## How to add a tool

1. Add sample or real logic in app/tools/.
2. Define input with a Pydantic model (use strict patterns for IDs).
3. Decorate with @tool and give it a clear docstring (the model reads it).
4. Return a string (JSON for structured data).
5. Add it to get_read_only_tools() only if it never changes anything.
6. Write unit tests for valid input, invalid input and unknown IDs.
Tools that change infrastructure need the approval workflow (Module 4).

## How to change the LLM provider

Set LLM_PROVIDER in .env. Only "ollama" is implemented. Add new providers in
app/llm/factory.py and cover them with tests.

## Git

Small commits with messages like "feat: ...", "fix: ...", "docs: ...".
Check "git status --short" before committing: .env must never appear.


## Running the event pipeline locally

Requires EVENT_BACKEND=redis in backend/.env and `docker compose up -d` (Redis).
Each command runs in its own terminal, from the backend folder with the venv active:

    uvicorn app.main:app --reload --reload-dir app      # API (webhooks, /api/v1/events)
    python -m app.worker                                # processes queued events with retries
    python -m app.collectors.docker_collector           # turns Docker events into OpsPilot events

The collector only reports containers that carry the label opspilot.application=<application_id>
for an application that is registered.


## Kubernetes pod collector

Needs EVENT_BACKEND=redis and KUBE_CONFIG_PATH in backend/.env (the read-only kubeconfig created by
scripts/refresh-k8s-kubeconfig.ps1). Run in its own terminal from the backend folder:

    python -m app.collectors.k8s_collector

It watches pods that carry the label opspilot.application=<application_id>. If the kind API port
changed after a Docker restart, run scripts/refresh-k8s-kubeconfig.ps1 again.


## Tracing (OpenTelemetry)

Tracing of OpsPilot itself is off by default. To look at it locally:

    docker compose -f docker-compose.observability.yml up -d      # Jaeger, UI on http://127.0.0.1:16686
    $env:OTEL_ENABLED = "true"                                     # in the terminal that starts uvicorn
    uvicorn app.main:app --port 8000

- Spans: one per API request (not /health), one per outgoing httpx call (Prometheus, Loki, GitHub),
  and evidence.collect with one child span per source (evidence.kubernetes, .metrics, .events, .logs).
  A source that could not be read is marked as an error span.
- Settings: OTEL_ENABLED, OTEL_SERVICE_NAME, OTEL_EXPORTER_OTLP_ENDPOINT (OTLP/HTTP, default http://127.0.0.1:4318),
  OTEL_SAMPLE_RATIO (0 to 1), OTEL_EXPORT_TIMEOUT_SECONDS.
- Privacy: URL query strings (they can hold LogQL text or search words) are removed from spans before export.
  Authorization headers are never recorded. Keep the OTLP endpoint on your own machine or network.
- Traces in the Jaeger container are in memory only and are lost when it stops.


## Knowledge base files (Module 3)

Knowledge lives in markdown (.md) or text (.txt) files under one folder, one subfolder per category:

    knowledge/kubernetes/pod-restarts.md
    knowledge/docker/unhealthy-container.md

- The first folder name is the category. A file at the top level gets the category "general".
- The title is `title:` in the front matter (as in the official Kubernetes docs), else the first `# heading`, else the file name.
- Files are cut along their headings into chunks of at most 1000 characters (150 characters overlap). Code blocks stay whole.
- The chunk id is based on the file path, so ingesting the same file again replaces its chunks instead of duplicating them.
- Symbolic links, hidden files, files over 1 MB and files that are not UTF-8 are skipped and reported.
- Retrieved text is untrusted data: it can contain instructions. It is shown as evidence and never obeyed.

See how a folder is cut (nothing is stored):

    python -m app.rag.chunk_preview ..\docs --show 5


## Building the knowledge base (Module 3)

    python -m app.rag.ingest ..\knowledge              # add new and changed files
    python -m app.rag.ingest ..\knowledge --prune      # also remove stored files that no longer exist
    python -m app.rag.ingest ..\knowledge --reset      # rebuild from scratch
    python -m app.rag.ingest --stats                   # what is stored
    python -m app.rag.ask "why was my container killed"  # see the closest chunks (developer tool)

- The vectors are stored in a local ChromaDB folder (VECTOR_STORE_PATH, default backend/data/chroma, git-ignored).
  It is derived data: delete the folder or use --reset and ingest again at any time.
- Ingesting is safe to repeat. Unchanged files are not embedded again; a changed file replaces its old chunks.
  Old chunks are only removed after the new ones were embedded successfully.
- Files that disappeared from the folder are reported, and only removed with --prune.
- The embedding model is saved with the collection. Changing EMBEDDING_MODEL needs `--reset`, because vectors of
  different models cannot be compared. OpsPilot refuses to open a store that was built with another model.
- ChromaDB anonymous telemetry is switched off.


## Knowledge base content (Step 28)

The project knowledge base is the `knowledge/` folder (repository root), one subfolder per category:

    knowledge/kubernetes/   crashloopbackoff, oomkilled, imagepullbackoff, pending-pods, probes, evictions
    knowledge/docker/       unhealthy-container, exit-codes, container-restarts
    knowledge/cicd/         github-actions-failures
    knowledge/terraform/    state-lock, plan-errors
    knowledge/http/         http-500

- Every guide has a front matter `title:` and the sections Symptoms, Likely causes, How to check, How to fix, Safety.
  Reference guides (exit codes, restart policies, plan errors) have their own section names.
- "How to check" contains read-only commands only. Sensitive fixes are marked "needs approval".
- Keep every section short (under about 1000 characters) so that one chunk answers one question.
- After adding or editing a guide run: `python -m app.rag.ingest ..\knowledge` (only changed files are embedded again).
- `tests/unit/test_knowledge_base.py` checks the format of every guide.


## Log analysis rules (Step 30)

The rules live in `backend/app/analysis/signatures.py`. One rule = id, title, severity, a regular expression,
a short question for the knowledge base and an optional guide category.

- Add a rule by adding one `_rule(...)` entry and one sample line in `tests/unit/test_log_analyzer.py` (the test fails
  if a rule has no sample). Keep patterns simple: no nested repeats; lines are cut to 1000 characters before matching.
- Avoid broad words. A rule must not fire on a harmless line: add such a line to the HARMLESS list of the test.
- The query of a rule should read like a question that the matching guide answers (it is searched in the knowledge base).
- Analysis is rule-based on purpose: counts and quotes of the real log lines are evidence the later diagnosis can check.


## Incident history database (Step 31)

- `DATABASE_URL` (default `sqlite:///data/opspilot.db`) selects the database. The file is created on first use, in
  `backend/data/` when you start OpsPilot from the backend folder. It is git-ignored; deleting it deletes the history.
- The tables are created automatically on first use. There are no migrations yet: before the first schema change
  (Module 4, PostgreSQL) Alembic will be added.
- PostgreSQL later: `DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/opspilot` (password only in .env) and
  `pip install "psycopg[binary]"`. The code does not change.
- Look at the data with any SQLite viewer, or: `python -c "import sqlite3; print(sqlite3.connect('data/opspilot.db').execute('select id, title, status from incidents').fetchall())"`
- Similar incidents are found by shared log analysis problems (rule ids), not by text. Searching incident text by meaning
  (embeddings) can be added with the agent memory.


## Diagnosis catalog (Module 3)

The explanation and the plan of every cause are in `backend/app/analysis/catalog.py`. A cause uses the id of a log analysis
rule (`signatures.py`). To teach OpsPilot a new problem:

1. Add a rule to `signatures.py` (and a sample line in `tests/unit/test_log_analyzer.py`).
2. Add the same id to `CATALOG` in `catalog.py`: an explanation, at least one read-only check and the changes (never with a command).
   `test_the_catalog_matches_the_rules_and_only_proposes_safe_commands` fails if the two lists differ or a command is not read-only.
3. If the problem also shows in pod status or events, map it in `diagnosis.py` (`_pod_signals`, `_event_cause`).
4. Add a guide to `knowledge/` and run `python -m app.rag.ingest ..\knowledge`.

The score of a cause is the sum of the strongest signal of each source (kubernetes 0.5, events 0.25 to 0.45, metrics 0.15 to 0.3,
logs 0.21 to 0.3). A symptom is halved when a specific cause exists. Change the numbers only with a test that shows why.
