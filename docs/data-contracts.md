# Data contracts

The domain schemas under `backend/app/schemas` use Pydantic v2. Read contracts validate ORM records with `model_validate(record)`. IDs are UUIDs. Timestamps require timezone offsets and normalize to UTC. Effective dates are calendar dates. JSON serialization preserves exact decimal values as strings.

| Contract module | Responsibility |
| --- | --- |
| `documents` | Source catalog records, document snapshot metadata and chunk content with coordinates. |
| `facts` | Fact identity, typed candidate values and fact version state. `FactVersionCreate` is an internal extraction contract with operational metadata and no verification override. |
| `evidence` | Exact passage, role and references to its fact and source versions. |
| `conflicts` | Candidate pair, status and review result. |
| `crawl_jobs` | Internal job timestamps, attempt counts and controlled error classifications. |
| `conversations` | Anonymous conversation and redacted message records. |
| `receipts` | Historical receipt, claim and evidence association records. |

The candidate-value contract accepts exactly the fields for the chosen value type and validates finite decimal values, ordered bounds, currency syntax and date ranges. Text-location contracts validate paired offsets and positive optional page numbers. PostgreSQL also checks relational integrity and verbatim excerpts against the stored snapshot.

Fact version read contracts exclude extraction metadata. Conversation reads exclude session identifiers. Document snapshot reads omit original archived storage locations, vectors and internal pipeline metadata. Conflict reads omit reviewer identifiers. These models are internal to the application. A future API will need endpoint-specific schemas and redaction. The receipt writer must validate supporting-evidence presence and semantic relevance before persisting a verified claim.

## Ingestion contracts

The CLI pipeline uses typed dataclasses under `app.ingestion.contracts`. `DiscoveredURL` carries canonical identity, validated original reference, provider, parent, priority, category and optional lastmod. `FetchResult` carries status, final URL, duration, validators, fixed failure categories and bounded raw bytes. `ArchiveResult` carries a relative storage reference, digest, type, size and deduplication outcome. `CrawlResult` records the job and source IDs, optional version ID, archive, failure category and raw change classification. None of these contracts are exposed as HTTP write or trigger endpoints.
