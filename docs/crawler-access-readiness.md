# Crawler access readiness

**Snapshot date:** 2026-12-18, after the operator-reported retry  
**Database:** configured local Pramaan database, after migration `0005_crawler_access_diagnostics`  
**Network activity:** the operator ran one document request after explicit resume confirmation; it returned HTTP 403. No further production requests were made during this follow-up.

## Current database state

| Metric | Observed |
| --- | ---: |
| Unique discovered source URLs | 55 |
| Pending jobs | 54 |
| Running jobs | 0 |
| Successful document fetches | 0 |
| Document attempts classified as access denied | 56 (all HTTP 403) |
| Other document failure categories | 0 |
| Archived banking documents | 0 |
| Document versions | 0 |
| Unique bytes in discovery-resource archives | 22,076 |
| Affected and paused hosts | `www.au.bank.in` (56 denials) |

The 22,076 archived bytes are discovery resources such as `robots.txt` and `llms.txt`, not banking-document bodies. The database contains no discovered `.pdf` URL candidates.

The operator explicitly resumed the paused host, which requeued 55 denied jobs. The next crawl made one page request, received another 403, and re-paused the host; 54 jobs remain queued and were not claimed. Totals are now 56 failed jobs and 54 queued jobs, with 56 completed attempts. The subsequent ordinary and URL-targeted crawl commands made zero page requests because the persistent host pause blocks claims.

The original brief's 20 failed and 14 pending jobs still do not match the configured database. The tagged [`au-live-inventory.json`](../data/raw/reports/au-live-inventory.json) is also an older snapshot: it records 55 inventory URLs and two document denials. These are different snapshots; no jobs were changed to force them to match.

## Discovery-source evidence

| Source | Latest recorded result | Distinct URLs from source | Parsing |
| --- | --- | ---: | --- |
| `https://www.au.bank.in/llms.txt` | HTTP 200, `text/plain` | 55 | Parsed; its inventory accounts for the discovered URLs |
| `https://www.au.bank.in/sitemap-index.xml` | HTTP 403 | 0 | Not parsed |
| `https://www.au.bank.in/sitemap.xml` | HTTP 403 | 0 | Not parsed |
| `https://www.au.bank.in/blog-sitemap.xml` | HTTP 403 | 0 | Not parsed |
| `https://www.au.bank.in/robots.txt` | HTTP 200, `text/plain` | 0 | Read for crawler policy; not a URL inventory |

The database has 55 `llms_txt` discovery observations and one seed observation, with the seed overlapping the 55-URL inventory. It records four successful `llms.txt` fetches, eight successful robots fetches, and five HTTP 403 attempts for each of the three sitemap URLs (15 sitemap denials total). Sitemap parsing was not executed because none of those requests returned a parseable sitemap.

All discovered document URLs in this database therefore came from `llms.txt` (plus its overlapping seed observation), not from sitemap contents. Discovery is not authorization to fetch a destination.

## HTTP 403 diagnostics and assessment

- The 55 historical page attempts and the new attempt returned HTTP 403 on one host. The new attempt's requested, normalized and final URLs all match (`https://www.au.bank.in/personal-banking/home-loan`); it used GET and did not redirect.
- The new page response recorded `content-type: text/html`, `server: cloudflare`, and `cf-ray: a6bddd465f12472b-BOM`. The response also contained a “Just a moment...” interstitial. Each sitemap URL's latest recorded denial likewise has Cloudflare response headers. This is direct evidence that a Cloudflare edge responded; it does not identify the specific Cloudflare product, policy, or rule that issued the denial.
- Historical attempts still lack their actual method, headers, content type and denial body; their GET method and normalized URL are inferred from the implementation/canonical URL. The new attempt provides the first captured response diagnostics.
- Denials span multiple URL paths/categories, but the records do not establish that only a particular content category is affected.
- No denied response body was archived and no document version was created. All 54 remaining jobs are queued, not successful.

**Assessment:** Access remains denied even after the operator's confirmed resume. Cloudflare response headers and the interstitial indicate the responding edge, but the reason/rule remains unknown. The crawler correctly paused again after one denial and preserved the other 54 jobs.

## Remediation and controlled verification

- The configured client remains a direct, verified-TLS GET client with a transparent crawler identity, bounded timeouts/connections, robots checks, allowlisted hosts and conservative request spacing. It does not inherit environment proxies, reuse cookies, impersonate browsers, rotate identities, or bypass denial controls.
- HTTP 401/403 page responses are terminal access-denied failures. Denial bodies are not archived; safe response headers and a short sanitized excerpt are recorded. The operator's new 403 re-paused the host; ordinary and URL-targeted crawls did not send more requests.
- The new Cloudflare response exposed a sanitizer edge case: entity-escaped and truncated HTML markup left part of a meta tag in the stored excerpt. The sanitizer now decodes before removing markup and strips incomplete trailing tags. Seven existing diagnostic fields were re-sanitized locally; request/job counts and Cloudflare response headers were left unchanged.
- Paused-queue crawl attempts now include an `access_paused_jobs` count and return a nonzero CLI status when no request can proceed due to the circuit. Previously, a blocked crawl could look like a successful empty run.
- The migration backfilled the `www.au.bank.in` pause from the original 55 denials; the latest attempt raised its persisted denial count to 56.
- An optional local HTML/PDF importer records an explicitly authorized file snapshot as `authorized_file_import`, with original bytes, SHA-256, source URL and acquisition timestamp. It does not create a successful live crawl or claim the content is current.
- The PostgreSQL migration advanced the database to `0005_crawler_access_diagnostics` without changing the then-existing counts: 55 sources, 55 jobs, 55 attempts and 0 versions. Referential-integrity checks found no orphan jobs, attempts or versions, and no duplicate active jobs.
- The local synthetic-site PostgreSQL integration test covers sitemap index and URL sets, `llms.txt`, HTML/PDF, duplicate bytes, redirects, 403 pause and authorized recovery, 404/429 outcomes, modified versions and archive hashes. Regression tests cover encoded/truncated denial markup and paused-queue CLI status. The complete backend suite passed: 89 tests.

The live request confirms production access has **not** been resolved. No further live request should be made until the site operator addresses the denial.

## Repository review

The ingestion pipeline has an operator CLI, a PostgreSQL frontier, a bounded HTTP transport, and an immutable archive. The React frontend is a scaffold. FastAPI exposes application and health endpoints. Extraction and answer generation are reserved packages, so the crawler can be validated independently.

The review fixed several crawler defects:

- Loading a persisted pause now blocks requests to that host. The fetcher serializes requests per host and checks the pause again before sending, including at redirect destinations.
- A request held by the pause stays queued. The readiness report counts HTTP access denials only when an actual 401 or 403 was received, and attributes redirects to the host that returned the response.
- Document, sitemap and plain-text requests now advertise their own supported media types. New denial records keep recognized phrases and selected response headers.
- Local imports have no fabricated HTTP status. Re-importing the same snapshot reuses its version, and any prior HTTP validator cannot make an imported snapshot appear to have been confirmed by a live 304.
- The acquisition-metadata migration now upgrades databases that already contain immutable document versions. The existing version guard is restored inside the migration transaction.

The review verified 93 backend tests on an isolated PostgreSQL and HTTP fixture, the frontend production build, and the configured database's migration state. The development database still reports 56 HTTP denials, 54 paused jobs, and zero archived banking documents.

## Organizer assistance and safe resumption

Please ask the organizers/site operator to:

1. Confirm the approved crawler identity, source scope, access mechanism and request rate, and whether the current user agent should be allowlisted.
2. Review the request at `2026-12-18 11:35:29 GMT`: `GET /personal-banking/home-loan`, HTTP 403, Cloudflare Ray ID `a6bddd465f12472b-BOM`. Older attempts do not have response headers or request IDs.
3. Supply an approved HTML/PDF snapshot if direct document access is not available.
4. Confirm whether the supplied 20-failure/14-pending snapshot refers to a different database or later crawl batch; it is not represented by the configured database inspected here.

Do not run another crawl or resume the host while the Cloudflare denial remains unresolved. The host is currently paused with 54 jobs queued. After the site operator confirms that the approved access path is enabled, an administrator can run:

```sh
cd backend
.venv/bin/python -m app.ingestion status --readiness
.venv/bin/python -m app.ingestion resume-access \
  --host www.au.bank.in --confirm-authorized
.venv/bin/python -m app.ingestion status --readiness
.venv/bin/python -m app.ingestion crawl --limit 5
```

The final crawl command is conditional on the operator's confirmation; `--limit 5` is a small validation batch, not permission to exceed the agreed rate or scope. The explicit resume command requeues old denied jobs as new attempts; it does not itself verify that the website's access policy has changed. If another 403 occurs, the circuit should pause the host again. For an approved supplied snapshot, use the `import-file` command in the [crawler operator guide](crawler-usage.md) instead of claiming a live crawl.
