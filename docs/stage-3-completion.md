# Stage 3 completion

## A. Stage 1 and Stage 2 audit

| Check | Status before | Correction | Final status |
| --- | --- | --- | --- |
| Layout, backend imports and frontend scaffold | Working foundation | Registered domain models and used the npm lockfile in install recipes. | Passed imports, reinstall, dev server and build. |
| Environment and documentation | Compose and application settings were mixed in the root example and the API doc was stale. | Clarified configuration, protected Docker contexts and documented the existing routes. | Passed Git ignore and credential checks. |
| Database and migrations | Existing PostgreSQL was healthy on port 15432. No revisions existed. | Bound new Compose services to loopback, moved extension creation to Alembic, and anchored migration paths to the config file. | Fresh Compose and existing development databases upgraded to head. |
| FastAPI health and testing | Five health tests passed with approved local socket access. | Added PostgreSQL constraints, migration and model tests plus Pydantic contract tests. | 33 tests passed. Live DB health returned 200 on connectivity and 503 on failure. |

See the [detailed audit](stage-1-2-audit.md) for the command-level baseline and corrective actions.

## B. Stage 3 deliverables

- Twelve domain tables cover sources, document versions, chunks, facts, fact versions, evidence, conflicts, crawl jobs, conversations, messages, answer receipts and claims. A thirteenth table normalizes claim-to-evidence links.
- PostgreSQL constraints and triggers enforce typed values, scoped identities, exact passages, immutable history, assistant-only receipt ownership and same-version evidence links. PostgreSQL stores financial values using exact `numeric`.
- Alembic revisions `0001_enable_vector`, `0002_domain_schema` and `0003_finalize_history_guards` provision pgvector and the domain schema. The final revision refreshes the append-only trigger for development databases first upgraded during implementation and freezes superseded fact versions.
- Pydantic v2 contracts validate typed values, UUIDs, timezone-aware timestamps and source coordinates. The [contract reference](data-contracts.md) lists all modules.
- The [schema reference](database-schema.md) documents columns, keys, indexes, retention, versioning and provenance with a Mermaid ER diagram. The [architecture](architecture.md), [development setup](development-setup.md) and [README](../README.md) reflect the new workflow.

## C. Verification

| Command or check | Actual result |
| --- | --- |
| Fresh Python 3.12 venv, `python -m pip install -r backend/requirements.txt`, `python -m pip check` | Passed, with no broken requirements. |
| `TEST_DATABASE_URL=… python -m pytest -q --tb=short` | 33 passed. Includes 5 original health tests, 5 Pydantic contract cases and 23 PostgreSQL cases. |
| `npm ci --offline --no-audit --no-fund`, `npm ls --depth=0`, `npm run build` | Passed with the locked dependencies, TypeScript and Vite. |
| Live Uvicorn and Vite localhost smoke tests | Root, liveness, database health, Swagger, ReDoc, OpenAPI and frontend returned HTTP 200. Database failure returned HTTP 503 with a generic detail. |
| `docker compose config --quiet` and disposable Compose startup | Passed. PostgreSQL reached healthy over TCP. |
| `alembic upgrade head --sql` | Passed. Reviewed extension creation, DDL dependencies, indexes, foreign keys and trigger creation. |
| `alembic upgrade head`, `alembic current`, `alembic check` | Passed on the clean Compose database and existing development database. Both reached `0003_finalize_history_guards` and reported no pending schema operations. |
| PostgreSQL migration test | Clean upgrade, extension-only upgrade, isolated downgrade to base and re-upgrade all passed. pgvector remained installed on downgrade. |
| `git diff --check`, `git diff --cached --name-only` and credential checks | No whitespace errors or staged files. Local environment files are ignored. |

## D. Remaining decisions

The embedding model, dimension, distance metric and specialized vector indexes are deferred. The placeholder accepts unconstrained vectors with explicit model metadata. Choose fixed-dimensional storage and backfill existing embeddings before indexing. Source authority classifications, canonical identifiers, content normalization and hashing rules belong to the authorized ingestion workflow.

The database guarantees passage containment and fact-version linkage. The future verification writer must validate that a passage supports the claim, require supporting evidence for verified claims, and commit each receipt and its claim links atomically. Retention durations, redaction and access policies for conversations and receipts also remain open. The Starlette health fixture emits a deprecation warning for its existing HTTP test client dependency.

## E. Recommended Stage 4

Implement controlled source registration and ingestion with an approved URL inventory, canonicalization, per-document authority, crawl-job tracking and synthetic HTML/PDF fixture tests. Extract and normalize source text, compare hashes under the source row lock, write new snapshots and chunk coordinates transactionally, and verify that unchanged sources, edits, reversions and temporary failures preserve earlier evidence.
