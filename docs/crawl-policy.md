# Crawl policy

Operate the crawler only within the approved public crawl scope. Check applicable site authorization and terms before live operation. The default allowlist contains only the exact hostname `www.au.bank.in`. A parent domain grants no permission to its subdomains.

## URL handling

The shared URL policy accepts HTTP and HTTPS at default ports. It resolves relative references, canonicalizes hostname casing and default ports, removes fragments and dot segments, normalizes unreserved percent escapes and removes common tracking parameters. Path casing, trailing slash, meaningful parameter values, parameter order and repeated keys are preserved. The crawler limits parameter count and distinct query variants per path within a discovery or crawl invocation.

Credentials, familiar session or token query fields, ambiguous path encodings, unapproved hosts, authentication and transaction path patterns, and typical static file types are rejected. Use exact host configuration and path prefixes to narrow a live scope. Distinct source URLs remain independent even when their bytes match. External canonical hints are ignored. Approved hints are stored for later review.

## Robots and pacing

Each origin's robots policy is fetched through the same secure transport and cached for an hour during an invocation. Temporary failures are cached for one minute. Case-insensitive exact product-token groups are combined and take precedence over wildcard groups. [Robots Exclusion Protocol](https://www.rfc-editor.org/rfc/rfc9309.html#section-2.2.1) The crawler uses the longest path match and gives Allow precedence on equal lengths. It observes supported Crawl-delay and Request-rate directives in addition to its minimum interval. It also reads Sitemap directives. HTTP 404 and 410 permit crawling without robots directives. HTTP 401 and 403 deny the origin. Temporary errors and invalid or unsupported responses defer requests. Robots redirects stay on the same host and cannot downgrade HTTPS.

HTTP 429 and 503 suspend request starts to that host, honoring Retry-After when provided. The pause is stored with the attempt or discovery snapshot and restored on subsequent CLI runs. The queue retries transient failures within the configured limit. Page responses with HTTP 401 or 403 instead create a persistent access-denied host pause and are never automatically retried. Queued work is preserved until an administrator explicitly confirms authorization with `resume-access`. HTTPS certificates are verified. The client uses a transparent crawler user agent and starts no browser or JavaScript execution.

## Network and content controls

The connection backend checks the approved host and port, resolves DNS, rejects the whole answer set when a nonpublic address appears, and dials a vetted numeric IP. It checks the connected peer before returning the socket to HTTP Core. The original origin remains the TLS SNI and certificate target. Every redirect re-enters the URL and robots checks. Proxy environment variables and cookies are disabled. No banking credentials, forms or transaction requests are accepted.

The fetcher sends GET with identity encoding and a resource-specific Accept header for pages, sitemaps or text discovery. It rejects compressed transport bodies, including gzip-only sitemap delivery, and enforces streaming limits. It rejects unsupported MIME types and document signatures. XML parsing rejects DTDs, entities and external resources. HTML parsing serves link discovery only. Access-denied bodies are never archived; only recognized diagnostic phrases and a safe response-header allowlist may be retained. Cookies and other credential-bearing headers are excluded.

Review network egress policy for any deployment. The client controls direct sockets and origin validation. It depends on the host's DNS, TLS trust store, HTTPX/HTTP Core transport behavior and local archive administrators. A public address may belong to a service outside the intended organizational scope. Public HTML remains untrusted and may contain sensitive-looking strings in arbitrary paths or markup. Scope review, restricted archive access and log access control still matter. JavaScript rendering remains deferred.
