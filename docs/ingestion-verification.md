# Document ingestion verification

> **Crawler access update:** The database and crawler changed after this historical verification was written. See the [crawler access readiness report](crawler-access-readiness.md) for the current queue, migration, access-denial evidence and verification results. The live results below describe an earlier run and are not the current database state.

## Environment and regression audit

The starting tree was clean at `c35d744`. No applicable AGENTS.md was present. The audit covered setup and architecture docs, environment examples, migration history, model relationships, and PostgreSQL session handling.

| Verification | Initial status | Issues and correction | Final status |
| --- | --- | --- | --- |
| FastAPI startup and health | The existing backend tests passed. | Checked Uvicorn with a reachable PostgreSQL fixture. | Live loopback GETs for root, liveness, DB health and OpenAPI returned HTTP 200. |
| PostgreSQL and Compose | Docker Desktop daemon socket unavailable. Port 15432 refused connections. | Used an isolated PostgreSQL 16 cluster with pgvector 0.6.0 under a temporary directory. The pgvector package was extracted locally. | PostgreSQL connectivity passed. Compose configuration validation passed. Startup of the existing Docker development database was not executed. |
| Alembic and model registration | Earlier migrations applied successfully on the isolated database. The existing Docker database revision could not be read. | Added `0004_ingestion` and preserved earlier revisions. | Clean upgrade, upgrade from `0003_finalize_history_guards`, isolated downgrade/re-upgrade and `alembic check` passed. 16 tables mapped. |
| Document versioning | The earlier schema required extracted text for every version. | Separated raw and extracted fields and kept extraction write-once. | Raw snapshots, extraction state checks and existing immutable history tests passed. |
| Existing backend tests | 33 passed on a clean archive of commit `c35d744` using PostgreSQL fixtures. | Updated the expected history trigger name and the head revision in regressions. | Existing tests passed in the combined suite. |
| Settings and dependencies | Existing settings and package checks passed. | Added bounded crawler settings, fixed failure codes and redacted stored/logged operational data. | `pip check` and ignore checks passed. |
| Frontend | Vite production build passed. | No frontend application changes were required. | `npm run build` passed again. |

## Implementation

- The CLI and crawler settings live in `backend/app/ingestion`. That package also contains shared contracts, provider parsers, robots and URL policy, the streaming HTTP transport, archive adapter, PostgreSQL repository and orchestration.
- The database adds `url_discovery_records`, `discovery_fetches` and `crawl_attempts`. It extends sources with HTTP validators, jobs with priority and leases, and versions with raw archive metadata. Migration `0004_ingestion` extends the existing schema in place. A downgrade refuses to discard raw version metadata when raw snapshots exist.
- CLI commands cover `discover`, `crawl`, `resume`, `refresh`, `retry-failed` and `status`. Status shows source inventory, individual job records, attempts, change outcomes, deduplication, storage size and refresh progress.
- New tests live in `backend/tests/ingestion` and `backend/tests/postgresql/test_ingestion.py`. The test-only website transport maps the fixture hostname to a locally bound HTTP server. Production loopback protections remain active.
- Modified files include the backend environment example, dependency manifest, database models and migration regressions, document read contract, Git ignores, README and ingestion documentation.

## Automated and local verification

| Command | Result |
| --- | --- |
| `TEST_DATABASE_URL=… python -m pytest -q --tb=short` | Historical baseline: 84 passed. The existing Starlette HTTP client deprecation warning remains. |
| Controlled website integration test | Passed overlapping discovery providers, nested sitemap cycles and limits, restricted paths, missing discovery resources, recursive discovery, PDF and HTML archival, HTTP 304, duplicate bytes and A → B → A reversion. |
| `python -m pip check`, `npm run build`, `docker compose config --quiet` | Passed. |
| `alembic current`, `alembic upgrade head`, `alembic check` | Historical baseline: isolated databases reached `0004_ingestion`. No pending operations were detected. |
| `python -m app.ingestion --help` and CLI smoke tests | Passed argument parsing and local status, discovery, bounded crawl and inventory inspection. |
| `git diff --check` and `git check-ignore data/raw/html/example.html .env backend/.env frontend/.env` | Passed. Archive files and environment files are ignored. |

## Historical controlled live results

The authorized, conservative run used `discover --source all` and then `crawl --limit 2` with concurrency 1 and a two-second minimum interval. The first discovery stopped at robots because a substring matcher selected an unrelated agent group. The corrected parser and regression case use exact case-insensitive product-token matching. Discovery then ran with the same user agent. [Robots Exclusion Protocol](https://www.rfc-editor.org/rfc/rfc9309.html#section-2.2.1)

| Metric | Actual result |
| --- | --- |
| Discovery resources retrieved | `robots.txt` and `llms.txt` returned HTTP 200. `llms.txt` was `text/plain`. |
| Sitemap index, main and blog resources | All three returned HTTP 403. Zero sitemaps parsed live. |
| llms.txt links | 77 references, of which 76 passed URL checks. One reference used an unapproved host. |
| Unique approved URLs | 55 across llms.txt and the seed, including 22 duplicate accepted references. |
| Live discovery-category counts | 34 products, 5 interest rates, 4 corporate, 3 eligibility, 3 policies, 2 blogs, 2 general, 1 fee, 1 support. |
| Page fetch attempts | 2. Both returned HTTP 403. Zero successful page fetches and zero retries. |
| HTML and PDF documents archived | 0 HTML, 0 PDF. Robots and llms.txt snapshots total 22,076 unique bytes. |
| Document versions and changes | Zero new, changed or unchanged live document versions. |
| Remaining queue | 53 jobs after the probe. Broader batch and live re-fetch were not executed. |

The two page denials and sitemap denials ended that historical live validation below the proposed 20-request batch. The older 53-job remainder and two page denials in this report are stale snapshots; the current configured database contains 55 failed jobs and zero queued jobs. The controlled PostgreSQL fixture verified HTML/PDF archival, conditional re-fetches and all change scenarios. Local reports are in the Git-ignored `data/raw/reports/` directory. `au-live-inventory.json` contains the historical approved inventory and `au-live-failed-jobs.json` records historical page denials.

## Security review

The crawler uses the exact configured host allowlist, normalizes and checks every redirect, evaluates robots by product token, and spaces requests by origin limits and Retry-After. The default HTTP transport rejects nonpublic DNS answers and connects to a checked numeric address while preserving the original TLS origin. The client disables proxy inheritance and cookies. The streaming fetcher rejects compressed responses and unsupported content signatures. XML parsing prohibits DTDs and entities. Malformed resources, denials and permanent failures receive fixed operational codes.

Operators should deploy with enforced network egress rules, reviewed URL scope and a trusted archive directory. The crawler has a process-independent PostgreSQL lock for CLI network runs sharing one database. It uses no browser execution or background distributed scheduler. See the [crawl policy](crawl-policy.md).

## Inputs for document extraction

The extraction pipeline can select raw document versions with an archive reference and digest, verify their bytes and use the original source and final URL as provenance. Version IDs, media type, crawl timestamps, processing state and historical snapshots are already stored. The database allows extraction fields to be written together once. Current indexed lookups continue to select ready versions.

Use the [operator guide](crawler-usage.md) for exact setup, migration, discovery, refresh, recovery and test commands.
