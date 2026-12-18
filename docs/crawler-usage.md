# Crawler usage

Use [development setup](development-setup.md) for Python and PostgreSQL. From the repository root, start the database:

```sh
docker compose up -d --wait db
```

If another service already uses port `5432`, set `POSTGRES_PORT=15432` in the root `.env`. In `backend/.env`, update the host and port in `DATABASE_URL` to `127.0.0.1:15432` and keep the existing database name and credentials. Run the Compose command again and wait for the database to become healthy.

From the repository root, enter `backend` and apply migrations. Run the rest of this guide from `backend`, where `.venv/bin/python` and the `app` package are available.

```sh
cd backend
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m alembic upgrade head &&
.venv/bin/python -m alembic current
```

Use `backend/.env.example` as the template for crawler settings. On Windows use `.venv\Scripts\python.exe`.

| Settings | Scope |
| --- | --- |
| `CRAWLER_ALLOWED_DOMAINS`, `CRAWLER_INCLUDE_PATHS`, `CRAWLER_EXCLUDE_PATHS`, `CRAWLER_INCLUDE_BLOGS` | Exact public hosts and path scope. Discovery resources bypass inclusion rules and still enforce destination checks and exclusions. |
| `CRAWLER_SEED_URLS`, `CRAWLER_LLMS_TXT_*`, `CRAWLER_SITEMAP_*`, `CRAWLER_RECURSIVE_DISCOVERY_ENABLED` | Enable and configure providers. Seed-only mode registers approved starting points. |
| `CRAWLER_MAX_DEPTH`, `CRAWLER_MAX_SITEMAP_DEPTH`, `CRAWLER_MAX_DISCOVERED_URLS`, `CRAWLER_MAX_QUERY_PARAMETERS`, `CRAWLER_MAX_QUERY_VARIANTS_PER_PATH` | Traversal, inventory and query bounds per invocation. |
| `CRAWLER_PRIORITY_OVERRIDES` | JSON mapping of category to score. See [architecture](crawler-architecture.md). |
| `CRAWLER_MAX_PAGES`, `CRAWLER_MAX_DISCOVERY_REQUESTS`, `CRAWLER_MAX_ROBOTS_REQUESTS`, `CRAWLER_CONCURRENCY`, `CRAWLER_MAX_REDIRECTS` | Separate HTTP request-start budgets, concurrent worker count and redirect bound. |
| `CRAWLER_REQUEST_TIMEOUT_SECONDS`, `CRAWLER_MIN_REQUEST_INTERVAL_SECONDS`, `CRAWLER_MAX_RETRIES`, `CRAWLER_USER_AGENT`, `CRAWLER_RESPECT_ROBOTS` | Network timing, retry limit and identity. Robots compliance is mandatory. |
| `CRAWLER_MAX_RESPONSE_BYTES`, `CRAWLER_MAX_DISCOVERY_BYTES`, `CRAWLER_STORAGE_PATH` | Streaming caps and local archive root. Relative paths are resolved from the repository root. |
| `CRAWLER_LEASE_SECONDS`, `CRAWLER_REFRESH_INTERVAL_HOURS` | Job ownership and freshness scheduling. |

## Discovery and operation

```sh
.venv/bin/python -m app.ingestion discover --source all --dry-run
.venv/bin/python -m app.ingestion discover --source all
.venv/bin/python -m app.ingestion status --inventory --limit 20 --offset 0
.venv/bin/python -m app.ingestion status --readiness

.venv/bin/python -m app.ingestion discover --source llms_txt
.venv/bin/python -m app.ingestion discover --source sitemap
.venv/bin/python -m app.ingestion discover --seed https://www.au.bank.in/

CRAWLER_CONCURRENCY=1 .venv/bin/python -m app.ingestion crawl --limit 20
.venv/bin/python -m app.ingestion crawl --url https://www.au.bank.in/ --limit 5
.venv/bin/python -m app.ingestion resume --limit 20
.venv/bin/python -m app.ingestion refresh --due --limit 20 --dry-run
.venv/bin/python -m app.ingestion refresh --due --limit 20
.venv/bin/python -m app.ingestion retry-failed --limit 10

.venv/bin/python -m app.ingestion status --jobs --job-status failed --limit 20
```

Discovery fetches only policy and discovery resources. Inspect approved and rejected candidates before any authorized document crawl. `status --readiness` reports source results, queue counts, success/failure categories, versions and access-denied diagnostics. Explicit retry queues only transient or interrupted attempts. Persistent HTTP 401/403 pauses the exact host; jobs not yet claimed stay queued, and denied jobs are excluded from automatic retry and refresh. Do not run `crawl`, `resume`, `refresh`, or `retry-failed` against a paused host to work around the pause.

After the organizer confirms an approved access path, an administrator can explicitly resume the exact allowlisted host. This requeues terminal access-denied jobs while retaining their previous attempts:

```sh
.venv/bin/python -m app.ingestion resume-access --host www.au.bank.in --confirm-authorized
```

An approved organizer-supplied snapshot can be ingested without a network request or a false live-crawl success:

```sh
.venv/bin/python -m app.ingestion import-file \
  --file /path/to/approved-document.pdf \
  --source-url https://www.au.bank.in/approved/document.pdf \
  --confirm-authorized
```

The importer accepts only local `.html`, `.htm`, or `.pdf` files whose bytes match the detected content type, and whose official source URL is in the exact configured host/path scope. It records an `authorized_file_import` version with an acquisition timestamp and source URL; imported content has no `crawled_at` and is not asserted to be current.

After interruption on an unpaused host, wait for the prior worker lease to expire, then use `resume`. A crawl blocked entirely by a persistent access pause returns exit status 1 and includes the per-host `access_paused_jobs` count; an empty unpaused queue remains a successful no-op. Exit status is 130 for interruption, 2 for invalid configuration or arguments and 1 for an operational error or a run with failures and no successful work. Partial success is visible in the JSON report.

Run the test suite with the [isolated PostgreSQL instructions](development-setup.md). Production network policy remains in force. The controlled end-to-end test supplies a loopback HTTP transport through a test-only injection point.

Do not run a live document batch until an authorized access path is confirmed. Use the [crawler access readiness report](crawler-access-readiness.md) to review current blockers and the exact organizer information needed. URL counts alone do not establish website coverage.
