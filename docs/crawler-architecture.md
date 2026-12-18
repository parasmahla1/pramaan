# Crawler architecture

The crawler stores exact response bytes and the metadata needed to reproduce their provenance. The ingestion CLI shares the FastAPI application's PostgreSQL connection settings and SQLAlchemy models. No crawler starts with the API.

```mermaid
flowchart TD
    Operator[Ingestion CLI] --> Discovery[Discovery service]
    Operator --> Workers[Async crawl workers]
    Discovery --> Providers[Seeds, robots, llms.txt and sitemap traversal]
    Providers --> HTTP[Bounded HTTP fetcher]
    Workers --> HTTP
    HTTP --> Policy[URL scope, robots rules and pinned public IP connections]
    Providers --> Inventory[Canonical URL inventory and provider observations]
    HTTP --> Links[HTML link parser]
    Links --> Inventory
    Inventory --> Frontier[PostgreSQL crawl jobs and attempts]
    Frontier --> Workers
    HTTP --> Storage[SHA-256 content-addressed raw archive]
    Storage --> Versions[PostgreSQL discovery snapshots and document versions]
```

## Discovery and inventory

The default seeds and discovery resources use the exact host `www.au.bank.in`. The homepage is the default seed. Discovery parses the published `/llms.txt`, `/sitemap-index.xml`, `/sitemap.xml`, `/blog-sitemap.xml` and permitted sitemap references from robots.txt. The declared URL extension has no role in XML validity. Namespace-aware parsing distinguishes `sitemapindex` and `urlset`. Traversal is breadth-first with cycle detection, an explicit depth limit and its own HTTP budget. Configured sibling sources continue after individual failures. Refresh a failed discovery resource by running discovery again. Fetch provenance records the first known parent sitemap. Archived index bytes preserve the full list of references, including repeated edges.

The llms.txt parser reads section headings, Markdown-style and bare links, descriptions and preferred section markers. A preferred marker influences crawl priority. Publisher descriptions and sitemap `lastmod` values are untrusted hints. Each obtained discovery snapshot records a hash and a reference to archived bytes when the response was validated and stored. Successfully parsed complete observations mark lost eligible references as removed, and repeated observations update last-seen and metadata. Failed or truncated observations preserve prior membership. The retained snapshots allow historical comparisons even when the current provenance row is refreshed.

All providers use the same canonical URL policy and PostgreSQL uniqueness constraint. A source can have provenance from several resources and methods. Approved HTML and PDF links go into the same inventory. HTML anchors and pagination links contribute candidates relative to the validated final URL and approved base tag. An unusable base prevents resolving relative links. The crawler preserves redirects and any in-scope canonical hint as metadata, with no automatic merging of separately observed URLs. The configured depth, URL and query-variant limits bound recursive discovery. Orphaned and unavailable resources can fall outside the inventory.

Priority is deterministic. Rates and fees rank highest, followed by eligibility, terms, products and support. PDF links and direct preferred or seed links get small boosts. Depth lowers the score. Configurable category priorities and time-based aging influence the eligible queue. Financial authority remains an independent per-document field.

## Queue, retries and recovery

`crawl_jobs` is the persistent frontier. Its partial unique index restricts each document to one queued or running job. A worker claims eligible rows using `FOR UPDATE SKIP LOCKED` and assigns a unique worker token and expiration timestamp. Each claim creates a `crawl_attempts` row. Page fetching and archive writes take place outside the claim transaction. Completion checks the lease and ownership token under a job lock. Updating source metadata, inserting a raw version and completing the job share a transaction.

`queued` includes scheduled retries. Retryable network issues, timeouts, temporary robots failures and selected HTTP responses use exponential backoff with jitter and respect Retry-After. Overload deferrals can delay work without spending retry allowance when the page request was never sent. A page response of HTTP 401 or 403 is an access-denied condition: the attempt is terminal, no response body is archived, and a persistent host control pauses further claims for the host that returned the denial, including after a redirect. Only one request at a time reaches a given host. Jobs waiting on a paused host remain queued and do not count as HTTP denials. This guard is seeded from existing denied attempt history during migration and is not cleared by time or `resume`. An administrator must run `resume-access --host <exact-allowlisted-host> --confirm-authorized` after authorization is confirmed; this requeues previous denied jobs as new attempts while retaining the original history. Invalid content and size violations get fixed failure or skip codes. An expired lease is recoverable up to the retry limit. Interrupted attempts remain in history. Explicit retries create new jobs, leaving terminal attempts intact. `resume` recovers expired leases and drains currently eligible work within a new budget.

A PostgreSQL advisory session lock allows one network CLI command per database at a time, with async workers inside that command. The lock uses an autocommit connection. Worker leases still fence late completions. These controls apply to operators sharing the same database. Run a separate scheduling invocation to refresh documents past the configured freshness interval. There is no resident scheduler.

An HTTP budget counts actual request starts, including redirects and attempts made by retries. Document, discovery and robots requests have separate counters. Each invocation also bounds job inspection, so disallowed jobs cannot keep a batch running indefinitely. Work that exhausts the request budget remains queued. Allow room for redirect hops when choosing a limit. URL registration alone spends no document requests.

Attempts record the original URL, normalized URL, final URL, GET method, redirect state, content type and an allowlist of non-secret response headers. Denial diagnostics retain recognized phrases; cookies and response bodies are never persisted. `status --readiness` reports discovery and crawl outcomes, paused hosts, archived versions, and the evidence available to assess access denials without guessing which network component produced them.

## Exact bytes and raw versions

Supported HTML, PDF, validated discovery XML and Markdown/plain text are stored as exact identity-encoded bytes. Content paths are relative to the configured archive root using `html/<prefix>/<sha256>.html`, `pdf/<prefix>/<sha256>.pdf`, and `discovery/<prefix>/<sha256>.xml` or `.txt`. Files are staged in the destination directory, flushed and atomically linked to their final name. Reuse checks the existing bytes. The database records digest, type, reference and size. Archive paths are independent of operator working directory.

A source row is locked when a successful job reads its latest version and allocates a new version number. Re-fetching identical bytes preserves the latest version. A reversion from A to B to A creates a third version and reuses A's archived file. A valid 304 preserves the prior version and its readable archive. Cache validators are only sent to the exact stored final URL. Failures leave archived history intact.

Database and filesystem commits are separate. A failed transaction or interruption can leave an unreferenced file. The next download can reuse it safely. An operator may review and collect orphan files after a grace period and with ingestion stopped. Back up PostgreSQL and the archive root together and keep the archive directory under trusted local ownership.

The extraction pipeline can use `source_documents.canonical_url`, `document_versions.id`, the requested and final URLs, `raw_sha256`, `raw_size`, `content_type`, `storage_uri` and crawl timestamps. The pipeline can read archive bytes through the storage contract, verify their checksum and populate extraction fields once on the same version. A raw version has no extracted text. The `ready` status identifies indexed versions. See the [schema reference](database-schema.md).

An explicitly authorized local file can be imported with `import-file`. It validates the HTML/PDF signature, archives exact bytes, and records `authorized_file_import`, acquisition time and source URL on a version. Imported versions have no crawl timestamp, record no HTTP status, create no successful crawl job and do not imply that the source is current. Re-importing the same latest local snapshot is idempotent. Importing changed bytes clears saved HTTP validators so the next authorized crawl fetches and verifies a full response.
