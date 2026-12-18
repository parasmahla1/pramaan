# Database schema

Pramaan uses one PostgreSQL database. Alembic owns the schema, including pgvector provisioning and database triggers that enforce immutable history. The application uses the SQLAlchemy 2.x mapping in `backend/app/models`.

```mermaid
erDiagram
    SOURCE_DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions
    SOURCE_DOCUMENTS o|--o{ CRAWL_JOBS : schedules
    DOCUMENT_VERSIONS ||--o{ DOCUMENT_CHUNKS : contains
    DOCUMENT_VERSIONS ||--o{ FACT_EVIDENCE : anchors
    DOCUMENT_CHUNKS o|--o{ FACT_EVIDENCE : locates
    FACTS ||--o{ FACT_VERSIONS : values
    FACTS ||--o{ CONFLICTS : reviews
    FACT_VERSIONS ||--o{ CONFLICTS : first_candidate
    FACT_VERSIONS ||--o{ CONFLICTS : second_candidate
    FACT_VERSIONS ||--o{ FACT_EVIDENCE : substantiates
    CONVERSATIONS ||--o{ MESSAGES : contains
    MESSAGES ||--o| ANSWER_RECEIPTS : records
    ANSWER_RECEIPTS ||--o{ RECEIPT_CLAIMS : checks
    FACT_VERSIONS o|--o{ RECEIPT_CLAIMS : used_by
    RECEIPT_CLAIMS ||--o{ RECEIPT_CLAIM_EVIDENCE : cites
    FACT_EVIDENCE ||--o{ RECEIPT_CLAIM_EVIDENCE : cited_by
```

## Columns and keys

Except for the claim-evidence association, each table has an `id uuid` primary key and `created_at timestamptz`. SQLAlchemy supplies UUIDv4 identifiers. PostgreSQL sets creation timestamps, and application database connections use UTC. Tables marked mutable below also have `updated_at timestamptz`, set on insert and updated by SQLAlchemy. A writer using raw SQL must supply identifiers and maintain `updated_at`. A question mark marks a nullable column. Enum columns use PostgreSQL `varchar` with named CHECK constraints. Enum changes require a migration to adjust the allowed values and column length if needed.

| Table and purpose | Additional fields | Foreign keys and constraints |
| --- | --- | --- |
| `source_documents`, mutable logical sources | `canonical_url text`, `original_url text`, `title text?`, `document_type enum`, `source_authority text?`, `status enum`, `last_crawled_at timestamptz?`, `last_successful_crawl_at timestamptz?` | Canonical URL is unique. Successful crawl time must be at or before the last attempt. Authority classification is configurable per document. |
| `document_versions`, immutable source snapshots with processing state | `source_document_id uuid`, `version_number integer`, `content_hash text`, `extracted_text text`, `storage_uri text?`, `http_status integer?`, `content_type text?`, `extractor_version text`, `processing_status enum`, `crawled_at timestamptz`, `published_at timestamptz?` | Source FK. Unique source and version number. Positive versions and HTTP status in 100–599. |
| `document_chunks`, searchable source excerpts | `document_version_id uuid`, `chunk_index integer`, `content text`, `section_heading text?`, `page_number integer?`, `start_offset integer?`, `end_offset integer?`, `token_count integer?`, `content_hash text`, `embedding vector?`, `embedding_model text?`, `embedding_version text?`, `search_vector tsvector` | Document version FK, unique version and zero-based chunk index. The unique pair `(id, document_version_id)` lets evidence reference a chunk in the same snapshot. Content must come from the snapshot. |
| `facts`, stable semantic identities with a mutable display name | `fact_type enum`, `entity_key text`, `entity_name text`, `attribute text`, `scope_key text`, `applicability jsonb` | Unique `(fact_type, entity_key, attribute, scope_key)`. Identity keys must be nonblank and applicability must be an object. |
| `fact_versions`, immutable typed candidates with mutable verification state | `fact_id uuid`, `version_number integer`, `value_type enum`, `numeric_value numeric?`, `numeric_min numeric?`, `numeric_max numeric?`, `text_value text?`, `boolean_value boolean?`, `unit text?`, `currency varchar(3)?`, `conditions jsonb`, `effective_from date?`, `effective_until date?`, `verification_status enum`, `extraction_metadata jsonb`, `verified_at timestamptz?`, `superseded_at timestamptz?` | Fact FK. Unique fact and positive version number. Unique `(id, fact_id)` for conflict consistency. Typed payload, finite numerics, ordered ranges, uppercase currency codes and status timestamps are checked. |
| `fact_evidence`, immutable copies of cited passages | `fact_version_id uuid`, `document_version_id uuid`, `document_chunk_id uuid?`, `supporting_passage text`, `start_offset integer?`, `end_offset integer?`, `page_number integer?`, `section_heading text?`, `evidence_hash text`, `evidence_role enum`, `extraction_method text` | Fact version and document version FKs. Optional composite FK `(document_chunk_id, document_version_id)` to a chunk in that snapshot. Unique `(id, fact_version_id)` for receipt evidence links. The passage must appear verbatim in the document and its linked chunk, when supplied. |
| `conflicts`, mutable review state for a distinct candidate pair | `fact_id uuid`, `first_fact_version_id uuid`, `second_fact_version_id uuid`, `conflict_type enum`, `description text`, `status enum`, `detected_at timestamptz`, `resolved_at timestamptz?`, `resolution_reason text?`, `resolved_by text?` | Fact FK and two composite FKs pairing each version ID with the same fact ID. Self-pairs are invalid. A unique expression index on the lesser and greater UUID rejects either ordering of a duplicate. Terminal reviews require a reviewer, reason and resolution time. |
| `crawl_jobs`, mutable job bookkeeping | `source_document_id uuid?`, `job_type enum`, `status enum`, `scheduled_at timestamptz`, `started_at timestamptz?`, `completed_at timestamptz?`, `attempt_count integer`, `http_status integer?`, `error_code enum?`, `error_message enum?` | Optional source FK for batch jobs. Attempts must be non-negative. Completion must follow start. Error fields accept only fixed codes and summaries. |
| `conversations`, mutable anonymous session metadata | `session_id uuid`, `language varchar(35)`, `status enum`, `expires_at timestamptz?` | Unique opaque UUIDv4 session identifier. Expiry must be at or after creation. |
| `messages`, immutable redacted transcripts | `conversation_id uuid`, `role enum`, `content text`, `language varchar(35)` | Conversation FK. Unique `(id, role)` for assistant-only receipts. |
| `answer_receipts`, immutable generation-time outcomes | `message_id uuid`, `message_role enum`, `overall_status enum`, `model_identifier text`, `verification_pipeline_version text`, `generated_at timestamptz`, `checked_at timestamptz` | Unique message ID and composite FK `(message_id, message_role)`. Role must be assistant. Check time must be at or after generation. |
| `receipt_claims`, immutable claim adjudications | `answer_receipt_id uuid`, `claim_index integer`, `claim_text text`, `claim_type enum`, `verification_status enum`, `fact_version_id uuid?`, `verification_reason text?` | Receipt and optional fact version FKs. Unique receipt and zero-based claim index. Verified claims require a fact version. Unique `(id, fact_version_id)` for evidence associations. |
| `receipt_claim_evidence`, immutable claim-to-evidence links | `receipt_claim_id uuid`, `fact_evidence_id uuid`, `fact_version_id uuid` | Primary key `(receipt_claim_id, fact_evidence_id)`. Composite FKs require the claim and evidence to share the same non-null fact version ID. |

## Versioning and search preparation

A source row represents a canonical URL. Stage 4 must normalize URLs and assign authority by document using reviewed source configuration. Source availability can change independently of its snapshots. The last successful crawl and source publication date are separate observations.

Create a document version once extracted text is available. Use `DocumentVersion.next_version_number()` within the same read-committed transaction as the insert. It locks the parent source row, flushes pending work and computes the next integer. The uniqueness constraint is the backstop for writers. Compare a candidate's normalized-content hash with the newest stored snapshot while holding that lock. Reuse the latest version for unchanged content and retry its processing if appropriate. An older matching hash can be a legitimate reversion and can be inserted as a new version. Hash computation and normalization are writer responsibilities. Record the extractor version and use immutable object references if archiving a source.

The current snapshot is the highest-numbered `ready` version, queried with `DocumentVersion.current()`. Pending and failed snapshots do not advance it. Commit chunk writes and activation together. PostgreSQL makes that transaction visible atomically and prevents a ready snapshot from reverting to pending or failed. The schema permits chunks to be added to a version after activation. Writers should publish the full chunk set when enabling a version and use a new snapshot for corrections to source text or chunk boundaries.

Chunks have a stored `tsvector` using PostgreSQL's `simple` configuration on the heading and content. A GIN index prepares keyword lookup across languages without choosing language-specific stemming. The embedding model and dimension are pending. The placeholder column is unconstrained `vector` with nullable values. Every stored vector must have a model and version. Before semantic indexing, select a model revision and dimension, audit or backfill vectors, migrate the column to `vector(n)` or introduce model-specific storage, and choose a distance metric and index.

## Facts, evidence and receipt history

Use a controlled product identifier for `entity_key`, a normalized field identifier for `attribute`, and a canonical `scope_key` covering variant, customer category, waiver criteria and other identity-relevant conditions. Use a documented default such as `general` for truly universal scope. Persist the corresponding structured conditions in `applicability`. Deduplicate on the four-column unique key. The writer must produce consistent identifiers and scope keys. Display names have no role in matching. Use version-level `conditions` for qualifiers of a candidate value within that identity.

`numeric` uses one exact decimal, `range` uses two closed bounds, `text` and `boolean` each use their own field, and `unknown` leaves every value field null. Zero is an explicit numeric value. Store the reported unit, including percentage versus basis points, and a three-letter currency code where applicable. Effective dates use inclusive calendar bounds when known. A null bound preserves uncertainty. Crawling and publication timestamps serve as provenance. Candidate versions can overlap in effective periods to support contradictory observations. Writers should serialize version allocation per fact, with the unique fact/version pair as a backstop.

Offsets are zero-based, end-exclusive Unicode code point positions in the whole immutable `extracted_text`, including any extraction separators. They are paired or both null. Page numbers are optional and one-based. PostgreSQL checks the exact substring when coordinates are present and checks verbatim containment when absent. A linked chunk must come from the same version, contain the passage and bound the evidence offsets where both sets of offsets are available. Sections and page numbers are extractor-supplied. Evidence roles are `supports` and `contradicts`. Null offsets can leave the exact occurrence ambiguous when text repeats.

Fact statuses are `unverified`, `verified`, `conflicting`, `superseded`, and `rejected`. New fact versions default to `unverified`. A verified candidate records when it was checked against source evidence. This state represents that check. Regulatory compliance is outside its semantics. Supersession requires a timestamp and freezes the historical version. Conflicts progress through `unresolved`, `resolved` or `dismissed` with review metadata. Review code must reason about scopes, dates and units before declaring a contradiction.

Receipts record `verified`, `partially_verified`, `conflicting`, `insufficient_evidence` or `refused`. Individual claims can be verified, conflicting, insufficiently evidenced or rejected. Persist a new receipt, ordered claims and evidence links atomically. The future receipt writer must require at least one supporting link for every verified claim, validate whether the passage supports the claim and derive the receipt-level status from the recorded results. The database checks fact linkage and rejects updates to existing receipt rows, claim rows and evidence links. Replaying a receipt follows the stored candidate and evidence IDs. A superseded fact can be detected from its status or supersession time without rewriting the old verdict.

## Indexes and retention

Canonical URLs, opaque session identifiers, version and chunk ordering, fact identities, receipt ownership and claim ordering use their unique indexes. The fact identity index also covers type and entity lookups. Composite unique pairs beginning with row IDs serve as FK targets. Non-unique indexes cover document-scoped hash lookup, a partial ready-version lookup, GIN keyword lookup, fact verification and validity, evidence by fact, version or chunk, FK lookups from conflicts and receipt evidence, unresolved conflict review by detection time, crawl scheduling by status and scheduled time, and conversation expiry. Message ordering uses `(conversation_id, created_at, id)`. PostgreSQL records insertion time per message, with the UUID giving a stable tie-breaker.

Source versions, chunks, facts, fact versions, conflicts, and evidence references use restrictive deletion rules. The exact evidence record is retained while a receipt uses it. Deleting a source that has crawl jobs only nulls their source link. Explicit conversation deletion cascades through messages, receipts, claims and claim-evidence links, leaving shared facts and evidence available. Rows can be purged through deliberate administrative procedures under the future retention policy. Set expiry and redact message content, claim text and verification reasons before persistence. Treat session identifiers as private, and keep customer identifiers, credentials, signed archival URLs and bank account information out of this schema.

## Migration operations

Run `python -m alembic upgrade head`, `python -m alembic current` and `python -m alembic check` from the backend environment. The first revision enables pgvector, the second creates the domain schema, and the third finalizes the history guards. The migration role needs privileges for extension creation or a DBA must provision pgvector beforehand in a schema visible on the connection search path. Domain downgrades remove application schema and data. Test them on a disposable database. The preceding extension revision deliberately retains pgvector on downgrade. See [Development setup](development-setup.md).
