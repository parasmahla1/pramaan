# Architecture

Pramaan uses a React and Vite frontend scaffold, a FastAPI backend and a single PostgreSQL 16 database with pgvector. The root route and versioned health probes are the current API surface. The database probe checks connectivity by running `SELECT 1`. The API creates no schema objects at startup.

Backend responsibilities already have reserved packages for ingestion, extraction, ledger, retrieval, verification, conflicts, change radar, security and AI integration. SQLAlchemy models share one metadata registry. Alembic applies transactional PostgreSQL migrations using the same database configuration as FastAPI. Pydantic schemas define internal data contracts for future writers and readers.

The provenance chain runs from a receipt claim through a fact version and its evidence to an immutable document version and optional chunk. Stable fact identities allow values and verification decisions to change over time while preserving the exact passage and value used for older answers. Each anonymous conversation owns its messages and receipts. A conversation purge removes the user-specific chain and leaves shared source and fact history intact.

The ingestion CLI combines seeds, llms.txt, sitemaps and HTML link discovery into a PostgreSQL URL inventory and leased crawl frontier. Validated responses are archived by SHA-256, and raw versions remain distinct from extracted and indexed versions. The [crawler architecture](crawler-architecture.md) describes the implementation.

The raw archive provides HTML and PDFs for text extraction and chunking. The database also provides keyword and vector storage for retrieval. See the [database schema](database-schema.md) and [data contracts](data-contracts.md).
