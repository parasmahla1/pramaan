# Development setup

Use Python 3.12+, Node.js 24 with npm, and Docker Compose. Run the commands below from the repository root unless noted.

```sh
cp .env.example .env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
make setup
docker compose config --quiet
docker compose up -d --wait db
```

The root `.env` supplies Compose's `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, and `POSTGRES_PORT`. Adjust the backend `DATABASE_URL` when those values change. For example, if Docker publishes PostgreSQL on port 15432, use that port in the backend URL. New Compose containers publish to loopback and keep database files in `postgres_data`.

The backend reads `backend/.env` and process environment variables. It requires `DATABASE_URL` using the `postgresql+psycopg` driver. Other settings are `APP_NAME`, `APP_ENV`, `DEBUG`, `FRONTEND_URL`, and the reserved `AWS_REGION`. The frontend example sets `VITE_API_BASE_URL` to `http://localhost:8000/api/v1` for future API calls. Keep `FRONTEND_URL` aligned with the Vite origin. Keep module-local environment files out of version control and pass deployment configuration independently.

```sh
cd backend
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m alembic current
.venv/bin/python -m alembic check
.venv/bin/python -m uvicorn app.main:app --reload
```

In another terminal, run `make frontend`. Check the API at `/`, `/api/v1/health`, `/api/v1/health/db`, `/docs`, and `/redoc` on port 8000. Run `docker compose down` to stop local Compose services and retain the volume.

## Tests

Run `.venv/bin/python -m pytest -q` from `backend` for health and schema contract tests. The PostgreSQL tests report skips if `TEST_DATABASE_URL` is unset. For the full suite, start an isolated instance. Use the port printed by `docker port` in place of `<port>`.

```sh
docker run --rm --detach --name pramaan-db-test \
  -e POSTGRES_DB=pramaan_test -e POSTGRES_USER=pramaan_test \
  -e POSTGRES_PASSWORD=change_me -p 127.0.0.1::5432 pgvector/pgvector:pg16
docker exec pramaan-db-test pg_isready -U pramaan_test -d pramaan_test
docker port pramaan-db-test 5432/tcp

cd backend
TEST_DATABASE_URL='postgresql+psycopg://pramaan_test:change_me@127.0.0.1:<port>/pramaan_test' \
  .venv/bin/python -m pytest -q
docker stop pramaan-db-test
```

Use a role that can create disposable databases and enable the installed vector extension in them. The test fixture requires a configured database name of `pramaan_test` or `pramaan_test_*`. It creates uniquely named databases from `template0`, runs migrations there, and drops only the databases it created. Data fixtures use synthetic values and reserved example domains. Tests include clean upgrade, extension-only upgrade, metadata drift, domain downgrade and re-upgrade. See the [schema reference](database-schema.md) for migration and data retention details.

## Document ingestion

Apply Alembic head before using the CLI. Set crawler configuration in `backend/.env` using the example variables, then run `.venv/bin/python -m app.ingestion discover --source all --dry-run` from `backend`. The archive defaults to the repository's ignored `data/raw/` directory. See [crawler usage](crawler-usage.md) for discovery, crawling, resume, refresh and status commands.
