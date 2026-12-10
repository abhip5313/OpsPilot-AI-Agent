# Installation (Windows, PowerShell)

## Prerequisites

- Python 3.13 (3.11 or newer should also work)
- Git
- Ollama (https://ollama.com/download), with the model: ollama pull llama3.2:3b
- Node.js and Docker are needed only in later modules

## 1. Get the code

    Set-Location C:\projects\opspilot-ai

## 2. Create and activate the virtual environment (first time only)

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1

If PowerShell blocks scripts:

    Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned

## 3. Install dependencies

    Set-Location backend
    python -m pip install --upgrade pip
    python -m pip install -r requirements-dev.txt

Verify that Python comes from the virtual environment:

    python -c "import sys; print(sys.executable)"

The path must contain opspilot-ai\.venv. Exact versions that worked are
recorded in backend\requirements-lock.txt.

## 4. Configure

    Copy-Item .env.example .env

Edit .env if needed. Never commit .env. Defaults work with local Ollama.

## 5. Run the tests

    python -m pytest -v

## 6. Run the server

    python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

Wait for "Application startup complete." and keep that window open.
Open http://127.0.0.1:8000/docs or call the API from a second window.

## 7. Terminal chat (optional)

    python -m app.agent.cli

## Troubleshooting

- "No module named uvicorn" (or any package): you are probably not using the
  virtual environment. Check sys.executable (step 3), then re-run the install.
- Never overwrite $env:Path in a session where the venv is active. It removes
  the venv from PATH while the (.venv) prompt still shows. Open a new window.
- Run pytest from the backend folder, not the project root.
- "ollama is not recognized": open a new terminal; if still failing, add
  %LOCALAPPDATA%\Programs\Ollama to your user PATH.
- Health calls fail right after start: the server needs several seconds to load.
- Chat is slow: a CPU-only 3B model can take 10 to 40 seconds per answer.


## Local Kubernetes (kind)

    kind create cluster --name local
    kubectl --context kind-local apply -f k8s\

Always pass --context kind-local so a real cluster in your kubeconfig is never touched.
To remove everything: kind delete cluster --name local


## Prometheus in kind

    kubectl --context kind-local apply -f k8s\monitoring\
    kubectl --context kind-local -n monitoring port-forward svc/prometheus 9090:9090

Prometheus is then available at http://127.0.0.1:9090 while the port-forward window stays open.


## Loki in kind

Loki and Grafana Alloy are applied together with Prometheus:

    kubectl --context kind-local apply -f k8s\monitoring\
    kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100

Loki is then available at http://127.0.0.1:3100 while the port-forward window stays open.
Logs and events are lost when the Loki pod restarts (emptyDir, development only).


## Running everything (Module 2)

Open one terminal per item, all with the virtual environment active in the backend folder unless noted.

1. Redis (project root): `docker compose up -d`
2. kind cluster and manifests (once): see "Local Kubernetes (kind)", "Prometheus in kind" and "Loki in kind" above
3. Port-forwards, one terminal each:
   `kubectl --context kind-local -n monitoring port-forward svc/prometheus 9090:9090`
   `kubectl --context kind-local -n monitoring port-forward svc/loki 3100:3100`
4. API: `uvicorn app.main:app --port 8000`
5. Event worker (needs EVENT_BACKEND=redis): `python -m app.worker`
6. Collectors (optional): `python -m app.collectors.docker_collector` and `python -m app.collectors.k8s_collector`
7. Tracing (optional): `docker compose -f docker-compose.observability.yml up -d`, then `$env:OTEL_ENABLED = "true"` before step 4

Settings for all of this are in backend/.env.example. Copy it to backend/.env and fill in only what you need.
Try the whole chain with: `Invoke-RestMethod "http://127.0.0.1:8000/api/v1/evidence/bundle?namespace=demo&application=demo-api&since_minutes=120"`


## RAG dependencies (Module 3)

`pip install -r requirements.txt` now also installs sentence-transformers (with torch) and chromadb. This is a large install
(about 3 GB, 5 to 15 minutes). The embedding model (about 90 MB) is downloaded from Hugging Face on first use and cached
in your user profile; after that RAG works offline. Check it with:

    python -m app.rag.embed_check "pod keeps restarting" "CrashLoopBackOff container restarts" "chocolate cake recipe"


## Incident database and agent memory (Module 3)

`pip install -r requirements.txt` also installs SQLAlchemy (incident history and notes) and langgraph-checkpoint-sqlite
(only used when CHECKPOINT_BACKEND=sqlite). Settings in backend/.env.example:

    DATABASE_URL=sqlite:///data/opspilot.db
    CHECKPOINT_BACKEND=memory
    CHECKPOINT_PATH=data/agent_memory.db

- Always start the server from the backend folder: the SQLite and ChromaDB paths are relative to it, and a start from another
  folder creates a new, empty database.
- To keep chat conversations after a restart set CHECKPOINT_BACKEND=sqlite in backend/.env.
- Pin the final versions of a working setup with: `pip freeze | Out-File -Encoding ascii requirements-lock.txt`

## Security scans with Trivy (Step 53)

The Security page shows Trivy reports. OpsPilot only reads them; you create them with a script. Docker Desktop must be running.
Trivy runs in a container (aquasec/trivy, a pinned version), nothing is installed on your computer.

    Set-Location C:\projects\opspilot-ai
    .\scripts\scan-local.ps1

- The first run downloads the vulnerability database (a few minutes). Later runs are faster.
- It scans the files that Git knows (tracked, or new and not ignored), so .env, deploy.env and secrets\ are never read by the container.
- It scans the images opspilot-backend:local and opspilot-frontend:local if they exist (`docker compose --profile app build`). `-SkipImages` scans the source only.
- Reports are written to backend\data\trivy\ (repo-fs.json, image-backend.json, image-frontend.json). Reload the Security page, or call /api/v1/security/summary.
- Reports from a CI run: download the JSON and copy it into the same folder (any file name like my-report.json).
- With Docker Compose the folder is inside the volume app-data: `docker cp .\my-report.json opspilot-backend:/app/data/trivy/` (create the folder first if needed). Check the container name with `docker compose ps`.
- Settings (all optional): SECURITY_REPORTS_DIR, SECURITY_MAX_REPORT_MB, SECURITY_MAX_REPORTS, SECURITY_MAX_FINDINGS_PER_REPORT, SECURITY_CACHE_SECONDS.

## Reports of a CI run (Step 54)

Every CI run keeps the Trivy reports for 14 days. To see them on the Security page:

1. GitHub: Actions tab, CI, the run you want. At the bottom, under Artifacts, download trivy-repo-fs, trivy-image-backend and trivy-image-frontend (three .zip files).
2. Import them (the files get the prefix ci-, so your local reports stay):

        Set-Location C:\projects\opspilot-ai
        .\scripts\import-ci-reports.ps1 $HOME\Downloads\trivy-repo-fs.zip, $HOME\Downloads\trivy-image-backend.zip, $HOME\Downloads\trivy-image-frontend.zip

3. Reload the Security page: ci-repo-fs.json, ci-image-backend.json and ci-image-frontend.json are listed next to repo-fs.json and so on.

The reports name vulnerable packages of your system. Keep the repository private, or the artifacts of a public repository can be downloaded by anyone.

## The whole stack in containers, with login (Step 55)

Docker Desktop must be running. Everything below runs from the project folder in PowerShell.

1. Create deploy.env (it holds secrets and is ignored by git: never commit it):

        Copy-Item deploy.env.example deploy.env
        python -c "import secrets; print(secrets.token_urlsafe(48))"

   Open deploy.env and set AUTH_JWT_SECRET to that value, and AUTH_BOOTSTRAP_ADMIN_PASSWORD to a password of 12 or more characters that does not contain the user name (admin).
2. Start it (the first build takes several minutes):

        docker compose --profile app up -d --build
        docker compose --profile app ps

   backend, worker, frontend and redis should be running; backend and frontend show healthy after a minute.
3. Check it (reads deploy.env, never prints the password):

        .\scripts\smoke-compose.ps1

4. Open http://127.0.0.1:8080 and log in as admin. The first administrator is created at the first start.
5. After the first successful login empty AUTH_BOOTSTRAP_ADMIN_PASSWORD in deploy.env and restart: `docker compose --profile app up -d`. Create other users on the Settings page or with POST /api/v1/users, and change the admin password.

The ports are bound to 127.0.0.1, so only your own computer can reach them. If the login page says it cannot reach the API, check CORS_ALLOWED_ORIGINS in deploy.env (exact origins) and the build argument OPSPILOT_API_URL.
Stop it with `docker compose --profile app down` (the data stays in the volumes app-data and redis-data; add -v to delete it).
