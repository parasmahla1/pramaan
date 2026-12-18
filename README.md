# Pramaan

Pramaan — **An Assistant That Proves Every Answer** — is an AI-powered banking assistant project for AU Small Finance Bank.

## Technology stack

- **Backend:** Python 3.12+, FastAPI, Uvicorn, SQLAlchemy, Alembic
- **Frontend:** React, TypeScript, Vite, Tailwind CSS, React Router, Axios, Lucide React
- **Database:** PostgreSQL 16 with pgvector, managed locally through Docker Compose
- **Tools:** pip, npm, Git, Make, and VS Code/Cursor-compatible project files

## Prerequisites

- Python 3.12 or newer
- Node.js and npm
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

Database defaults are provided for local development. If you change the database password, update `DATABASE_URL` in the relevant `.env` files and set `POSTGRES_PASSWORD` in the environment used by Docker Compose.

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
npm install
npm run dev
```

Vite prints the local URL (normally `http://localhost:5173`). On Windows, use the same commands in PowerShell.

## Database setup

Start PostgreSQL with pgvector:

```sh
docker compose up -d db
```

Check service health and stop the database:

```sh
docker compose ps
docker compose down
```

The database is exposed on port `5432` and its data persists in the `postgres_data` Docker volume. On first initialization, Compose enables the installed pgvector extension. By default, Compose uses `pramaan_db`, `pramaan_user`, and the development-only password `change_me`. Set `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, or `POSTGRES_PORT` in the shell or a Compose `.env` file to override these defaults. Keep the credentials in `DATABASE_URL` in `backend/.env` aligned with those Compose values.

Run the database initialization step once the database is healthy to ensure the pgvector extension exists (this does not create business tables):

```sh
cd backend
.venv/bin/python -m app.db.init_db
```

Database migrations use Alembic and the `DATABASE_URL` configured for the backend. Create a migration after adding SQLAlchemy models, then apply it:

```sh
cd backend
.venv/bin/alembic revision --autogenerate -m "describe schema change"
.venv/bin/alembic upgrade head
```

Import new model modules from `app/models/__init__.py` so Alembic can detect their metadata during autogeneration. Check the current migration revision with `.venv/bin/alembic current`. No initial migration is included because the backend has no business tables yet.

Run backend tests from the repository root with:

```sh
cd backend
.venv/bin/python -m pytest
```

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
