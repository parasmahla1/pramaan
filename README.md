# Pramaan

Pramaan — **An Assistant That Proves Every Answer** — is an AI-powered banking assistant project for AU Small Finance Bank.

## Technology stack

- **Backend:** Python 3.12+, FastAPI, Uvicorn, SQLAlchemy, Alembic
- **Frontend:** React, TypeScript, Vite, Tailwind CSS, React Router, Axios, Lucide React
- **Database:** PostgreSQL 16 with pgvector, managed locally through Docker Compose
- **Tools:** pip, npm, Git, Make, and VS Code/Cursor-compatible project files

## Prerequisites

- Python 3.12 or newer
- Node.js 24 and npm
- Docker Engine/Desktop with the Docker Compose plugin
- Git
- GNU Make (optional; commands can also be run directly)

## Project structure

```text
pramaan/
├── backend/       # FastAPI application and tests
├── frontend/      # React + TypeScript + Vite scaffold
├── widget/        # Future embeddable widget documentation
├── evaluation/    # Evaluation data, generators, runners, and reports
├── infrastructure/# Local infrastructure documentation
├── docs/          # Architecture, setup, and API contract documentation
├── scripts/       # Project helper scripts
├── docker-compose.yml
├── Makefile
└── .env.example
```

## Environment configuration

Copy the example files and adjust local values as needed. Do not commit `.env` files or real credentials.

**macOS/Linux**

```sh
cp .env.example .env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
Copy-Item backend/.env.example backend/.env
Copy-Item frontend/.env.example frontend/.env
```

Database defaults are provided for local development. If you change the database password, update `DATABASE_URL` in `backend/.env` and set `POSTGRES_PASSWORD` in the environment used by Docker Compose.

## Backend setup

**macOS/Linux**

```sh
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt
cd backend
.venv/bin/python -m uvicorn app.main:app --reload
```

**Windows PowerShell**

```powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Set-Location backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

The application information endpoint is available at `http://localhost:8000/`.
API health checks are available at `/api/v1/health` and `/api/v1/health/db`.
Interactive API documentation is available at `/docs` (with ReDoc at `/redoc`).

## Frontend setup

```sh
cd frontend
npm ci
npm run dev
```

Vite prints the local URL (normally `http://localhost:5173`). On Windows, use the same commands in PowerShell.

## Database setup

From the repository root, start PostgreSQL.

```sh
docker compose up -d --wait db
```

If port `5432` is already in use, set `POSTGRES_PORT=15432` in the root `.env` and update the host and port in `backend/.env` to `127.0.0.1:15432`. Run the Compose command again. Once the database is healthy, apply the Alembic migrations from `backend`.

```sh
cd backend
.venv/bin/python -m alembic upgrade head &&
.venv/bin/python -m alembic current
```

Compose publishes PostgreSQL to localhost on port `5432` by default and retains data in the `postgres_data` volume. Set `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, or `POSTGRES_PORT` in the root Compose environment and update `DATABASE_URL` in `backend/.env` to match. Alembic enables pgvector and creates the domain schema. On Windows, use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

## Document ingestion

After applying Alembic head, check `backend/.env.example` for crawler scope and budgets. Use discovery-only commands to inspect source metadata; do not start a document crawl when an access-denied host is paused or authorization is unresolved. From `backend`:

```sh
.venv/bin/python -m app.ingestion discover --source all --dry-run
.venv/bin/python -m app.ingestion status --readiness
```

Only resume a paused host after the organizer confirms an approved access path. A supplied official HTML/PDF snapshot can be recorded without labeling it as a live crawl:

```sh
.venv/bin/python -m app.ingestion resume-access --host www.au.bank.in --confirm-authorized
.venv/bin/python -m app.ingestion import-file --file /path/to/approved.html \
  --source-url https://www.au.bank.in/approved/source --confirm-authorized
```

See the [crawler guide](docs/crawler-usage.md), [crawler access readiness report](docs/crawler-access-readiness.md), and [historical ingestion verification report](docs/ingestion-verification.md).

## Tests

From `backend`, run `.venv/bin/python -m pytest -q`. Set `TEST_DATABASE_URL` for the full PostgreSQL integration suite using the isolated setup in [Development setup](docs/development-setup.md). From `frontend`, run `npm run build` to verify TypeScript and the production build.

See the [database schema](docs/database-schema.md), [development environment audit](docs/development-environment-audit.md) and [database verification report](docs/database-verification.md).

## Make commands

GNU Make is available on macOS/Linux and can be installed on Windows (for example through winget or Chocolatey). From the repository root:

```sh
make setup     # Create backend venv, install Python and npm dependencies
make backend   # Run the backend with reload enabled
make frontend  # Run the Vite development server
make db-up     # Start PostgreSQL
make db-down   # Stop Compose services
make clean     # Remove generated Python and frontend dependencies/build output
```

The Makefile uses POSIX shell commands and is intended for macOS/Linux or compatible shells. Windows users can use the PowerShell commands above.
