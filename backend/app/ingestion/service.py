"""Discovery and bounded asynchronous workers over the persistent frontier."""
import asyncio
from collections import Counter, deque
from dataclasses import dataclass, field, replace
from urllib.parse import urljoin, urlsplit

from app.ingestion.config import CrawlerSettings
from app.ingestion.contracts import (
    ArchiveResult, ContentKind, CrawlResult, DiscoveredURL, DiscoveryMethod, Failure, FetchResult,
    Link, Validators,
)
from app.ingestion.discovery import PageLinks, parse_llms, parse_sitemap, rank
from app.ingestion.fetcher import Budget, Fetcher
from app.ingestion.policy import URLRejected
from app.ingestion.repository import Claim, Repository
from app.ingestion.storage import RawStorage
from app.models import DiscoveryFetch
from app.models.enums import CrawlJobType


@dataclass
class DiscoveryReport:
    max_urls: int
    seen: set[str] = field(default_factory=set)
    query_variants: dict[str, set[str]] = field(default_factory=dict)
    by_provider: Counter = field(default_factory=Counter)
    by_category: Counter = field(default_factory=Counter)
    rejected: Counter = field(default_factory=Counter)
    sources: dict[str, dict] = field(default_factory=dict)
    duplicate: int = 0
    sitemaps: int = 0
    child_sitemaps: int = 0

    def summary(self) -> dict:
        return {
            "approved_urls": len(self.seen), "duplicates": self.duplicate,
            "by_provider": dict(self.by_provider), "by_category": dict(self.by_category),
            "rejected": dict(self.rejected), "sitemaps": self.sitemaps,
            "child_sitemaps": self.child_sitemaps, "sources": self.sources,
        }


class Ingestion:
    def __init__(self, settings: CrawlerSettings, repository: Repository, storage: RawStorage, fetcher: Fetcher):
        self.settings = settings
        self.repository = repository
        self.storage = storage
        self.fetcher = fetcher
        self.policy = settings.policy()
        fetcher.on_robots = self._record_robots

    async def load_host_pauses(self) -> None:
        for url, date in await asyncio.to_thread(self.repository.host_pauses):
            self.fetcher.pause_host(url, date)
        for host in await asyncio.to_thread(self.repository.paused_access_hosts):
            self.fetcher.pause_access(host)

    async def _archive(self, result: FetchResult) -> ArchiveResult | None:
        if result.body is None or result.kind is None or result.sha256 is None:
            return None
        return await asyncio.to_thread(self.storage.save, result.kind, result.body, result.sha256)

    async def _snapshot(
        self, method: DiscoveryMethod, result: FetchResult, parent: str | None = None,
    ) -> DiscoveryFetch:
        failure = result.failure
        try:
            archive = await self._archive(result)
        except (OSError, ValueError):
            archive = None
            failure = Failure.STORAGE
        return DiscoveryFetch(
            method=method, requested_url=result.requested_url, final_url=result.final_url,
            normalized_url=result.normalized_url, request_method=result.request_method,
            redirected=result.redirected, response_headers=result.response_headers,
            response_message=result.response_message,
            parent_url=parent, http_status=result.status, content_type=result.content_type,
            failure=failure, sha256=result.sha256, storage_uri=archive.reference if archive else None,
            size=archive.size if archive else None, duration_ms=result.duration_ms,
            fetched_at=result.fetched_at, retry_after=result.retry_after,
        )

    async def _record_robots(self, result: FetchResult) -> None:
        snapshot = await self._snapshot(DiscoveryMethod.ROBOTS, result)
        await asyncio.to_thread(self.repository.record_discovery, snapshot)

    async def _candidates(
        self, links: list[Link], report: DiscoveryReport, method: DiscoveryMethod, origin: str, *,
        base: str | None = None, parent: str | None = None, depth: int = 0,
    ) -> tuple[list[DiscoveredURL], bool]:
        accepted: dict[str, DiscoveredURL] = {}
        complete = True
        for link in links:
            try:
                canonical = self.policy.url(link.url, base)
            except URLRejected as error:
                report.rejected[("invalid:" if error.invalid else "disallowed:") + error.reason] += 1
                continue
            rules = await self.fetcher.robots_for(canonical)
            if rules.status == "unavailable":
                # Queue the URL so a later attempt can re-check robots without
                # ever fetching the page while policy is unavailable.
                report.rejected["deferred:robots_unavailable"] += 1
                complete = False
            elif not rules.allows(canonical):
                report.rejected["disallowed:robots"] += 1
                continue
            if canonical not in report.seen and len(report.seen) >= report.max_urls:
                report.rejected["disallowed:inventory_limit"] += 1
                complete = False
                continue
            path, _, query = canonical.partition("?")
            if query:
                variants = report.query_variants.setdefault(path, set())
                if query not in variants and len(variants) >= self.settings.max_query_variants_per_path:
                    report.rejected["disallowed:query_variants"] += 1
                    complete = False
                    continue
                variants.add(query)
            category, priority = rank(link, method, depth, self.settings.priority_overrides)
            candidate = DiscoveredURL(
                original_url=urljoin(base or canonical, link.url.strip()).split("#", 1)[0], canonical_url=canonical, discovery_source_url=origin,
                method=method, depth=depth, category=category, priority=priority, parent_url=parent,
                anchor=link.anchor, description=link.description, preferred=link.preferred,
                last_modified=link.last_modified,
            )
            report.by_provider[method] += 1
            if canonical in report.seen:
                report.duplicate += 1
            else:
                report.by_category[category] += 1
                report.seen.add(canonical)
            if canonical not in accepted or candidate.priority > accepted[canonical].priority:
                accepted[canonical] = candidate
        return list(accepted.values()), complete

    async def discover(self, source: str, seeds: list[str] | None = None) -> dict:
        report = DiscoveryReport(self.settings.max_discovered_urls)
        roots = seeds if seeds is not None else self.settings.seed_urls
        roots = [self.policy.url(url) for url in roots]
        for seed in roots if source in ("all", "seed") or seeds is not None else ():
            candidates, _ = await self._candidates([Link(seed)], report, DiscoveryMethod.SEED, seed)
            await asyncio.to_thread(self.repository.observe, DiscoveryMethod.SEED, seed, candidates)
        if source in ("all", "llms_txt") and self.settings.llms_txt_enabled:
            await self._resource(self.settings.llms_txt_url, DiscoveryMethod.LLMS_TXT, report)
        if source in ("all", "sitemap") and self.settings.sitemap_enabled:
            await self._sitemaps(roots, report)
        status = await asyncio.to_thread(self.repository.status)
        return {
            **report.summary(), "queue_size": status["jobs"].get("queued", 0),
            "discovery_requests": self.fetcher.discovery.consumed, "robots_requests": self.fetcher.robots.consumed,
            "robots": {item.requested_url: {
                "http_status": item.status, "failure": item.failure, "final_url": item.final_url,
            } for item in self.fetcher.robots_results},
        }

    async def _sitemaps(self, roots: list[str], report: DiscoveryReport) -> None:
        queue: deque[tuple[str, int]] = deque()
        parents: dict[str, str | None] = {}
        visited: set[str] = set()

        def enqueue(raw: str, base: str | None, depth: int, parent: str | None) -> None:
            try:
                url = self.policy.url(raw, base, auxiliary=True)
            except URLRejected as error:
                report.rejected[("invalid:" if error.invalid else "disallowed:") + error.reason] += 1
                return
            if url in parents:
                if parents[url] is None and parent and url not in visited:
                    parents[url] = parent
                return
            if depth > self.settings.max_sitemap_depth:
                report.rejected["disallowed:sitemap_depth"] += 1
            elif len(parents) >= self.settings.max_discovered_urls and url not in parents:
                report.rejected["disallowed:sitemap_inventory_limit"] += 1
            elif not self.settings.include_blogs and "blog" in urlsplit(url).path.casefold():
                report.rejected["disallowed:blogs_disabled"] += 1
            else:
                parents[url] = parent
                queue.append((url, depth))

        for url in self.settings.sitemap_urls:
            enqueue(url, None, 0, None)
        origins = {f"{urlsplit(url).scheme}://{urlsplit(url).netloc}" for url in [*roots, *self.settings.sitemap_urls]}
        for origin in sorted(origins):
            rules = await self.fetcher.robots_for(origin + "/")
            for reference in rules.sitemaps:
                enqueue(reference, origin + "/robots.txt", 0, origin + "/robots.txt")

        while queue and self.fetcher.discovery.remaining and len(visited) < self.settings.max_discovery_requests:
            url, depth = queue.popleft()
            if url in visited:
                continue
            visited.add(url)
            parent = parents[url]
            result_url, children = await self._resource(url, DiscoveryMethod.SITEMAP, report, parent)
            visited.add(result_url)
            if parent and not parent.endswith("/robots.txt"):
                report.child_sitemaps += 1
            for child in children:
                enqueue(child, result_url, depth + 1, url)
        if queue:
            report.rejected["disallowed:sitemap_fetch_limit"] += len(queue)

    async def _resource(
        self, raw_url: str, method: DiscoveryMethod, report: DiscoveryReport, parent: str | None = None,
    ) -> tuple[str, list[str]]:
        url = self.policy.url(raw_url, auxiliary=True)
        result = await self.fetcher.fetch(url, method.value)
        children: list[str] = []
        links: list[Link] = []
        complete = False
        if result.failure is None and result.body is not None:
            try:
                limit = self.settings.max_discovered_urls
                if method == DiscoveryMethod.LLMS_TXT:
                    links, complete = await asyncio.to_thread(parse_llms, result.body, limit)
                    if not links and not result.body.strip():
                        result = replace(result, failure=Failure.INVALID_DISCOVERY, body=None)
                else:
                    sitemap = await asyncio.to_thread(parse_sitemap, result.body, limit)
                    links, children, complete = sitemap.links, sitemap.children, sitemap.complete
                    report.sitemaps += 1
            except ValueError:
                result = replace(result, failure=Failure.INVALID_DISCOVERY, body=None)
        snapshot = await self._snapshot(method, result, parent)
        if snapshot.failure is None:
            candidates, eligible_complete = await self._candidates(
                links, report, method, url, base=result.final_url, parent=parent,
            )
            added, removed, modified, _ = await asyncio.to_thread(
                self.repository.observe, method, url, candidates,
                complete=complete and eligible_complete, snapshot=snapshot,
            )
        else:
            added = removed = modified = 0
            await asyncio.to_thread(self.repository.record_discovery, snapshot)
        report.sources[url] = {
            "final_url": result.final_url, "http_status": result.status, "failure": snapshot.failure,
            "content_type": result.content_type, "references": len(links),
            "child_references": len(children), "added": added, "removed": removed, "modified": modified,
            "archive": snapshot.storage_uri,
        }
        return result.final_url, children

    async def crawl(
        self, limit: int, url: str | None = None, *, job_type: CrawlJobType | None = None,
    ) -> dict:
        if not 1 <= limit <= self.settings.max_pages:
            raise ValueError("crawl limit outside configured page request budget")
        self.fetcher.pages = Budget(limit)
        source_id = None
        report = DiscoveryReport(self.settings.max_discovered_urls)
        if url:
            canonical = self.policy.url(url)
            category, priority = rank(Link(canonical), DiscoveryMethod.SEED, 0, self.settings.priority_overrides)
            _, _, _, source_id = await asyncio.to_thread(
                self.repository.observe, DiscoveryMethod.SEED, canonical,
                [DiscoveredURL(canonical, canonical, canonical, DiscoveryMethod.SEED, 0, category, priority)],
                target=True,
            )
        recovered = await asyncio.to_thread(self.repository.recover, max(20, limit * 4))
        outcomes: Counter = Counter()
        changes: Counter = Counter()
        failures: Counter = Counter()
        archives: Counter = Counter()
        archived_bytes = reused = inspected = 0
        inspection_limit = max(20, limit * 4)

        async def worker() -> None:
            nonlocal archived_bytes, inspected, reused
            while self.fetcher.pages.remaining and inspected < inspection_limit:
                inspected += 1
                claim = await asyncio.to_thread(self.repository.claim, source_id, job_type)
                if claim is None:
                    break
                outcome = await self._crawl_claim(claim, report)
                outcomes[outcome.outcome] += 1
                if outcome.change:
                    changes[outcome.change] += 1
                if outcome.failure:
                    failures[outcome.failure] += 1
                if outcome.archived_kind:
                    archives[outcome.archived_kind] += 1
                    archived_bytes += outcome.archived_bytes
                    reused += outcome.archive_reused
                if outcome.failure == Failure.BUDGET:
                    break

        async with asyncio.TaskGroup() as workers:
            for _ in range(min(self.settings.concurrency, limit)):
                workers.create_task(worker())
        status = await asyncio.to_thread(self.repository.status)
        paused_jobs = await asyncio.to_thread(
            self.repository.paused_queued_access_jobs, source_id, job_type,
        )
        return {
            "recovered": recovered, "page_requests": self.fetcher.pages.consumed,
            "robots_requests": self.fetcher.robots.consumed, "outcomes": dict(outcomes),
            "changes": dict(changes), "failure_reasons": dict(failures),
            "archives_by_type": dict(archives), "received_archive_bytes": archived_bytes,
            "deduplicated_downloads": reused, "versions_created": changes["new"] + changes["changed"],
            "recursive_discovery": report.summary(),
            "queue_size": status["jobs"].get("queued", 0),
            "access_paused_jobs": paused_jobs,
        }

    async def _crawl_claim(self, claim: Claim, report: DiscoveryReport) -> CrawlResult:
        validators = claim.validators
        if not claim.latest_ref or not await asyncio.to_thread(self.storage.exists, claim.latest_ref):
            validators = Validators()
        result = await self.fetcher.fetch(claim.url, validators=validators)
        result = replace(result, requested_url=claim.original_url)
        archive = None
        canonical_hint = None
        discovered = 0
        if result.failure is None:
            try:
                archive = await self._archive(result)
                if result.status == 304:
                    # A conditional success must still reference a readable archive.
                    await asyncio.to_thread(self.storage.read, claim.latest_ref)
            except (OSError, ValueError):
                result = replace(result, failure=Failure.STORAGE)
        if archive is not None and result.kind == ContentKind.HTML:
            page = PageLinks(self.settings.max_discovered_urls)
            try:
                await asyncio.to_thread(self._parse_page, page, result.body)
            except (ValueError, AssertionError):
                page.complete = False
            if page.canonical:
                try:
                    canonical_hint = self.policy.url(page.canonical, result.final_url)
                except URLRejected:
                    pass
            if self.settings.recursive_discovery_enabled and claim.depth < self.settings.max_depth:
                base = result.final_url
                if page.base:
                    try:
                        base = self.policy.url(page.base, base)
                    except URLRejected:
                        # An invalid document base cannot safely resolve relative URLs.
                        page.links = [link for link in page.links if link.url.lower().startswith(("https://", "http://"))]
                        page.complete = False
                candidates, _ = await self._candidates(
                    page.links, report, DiscoveryMethod.LINK, claim.url, base=base,
                    parent=claim.url, depth=claim.depth + 1,
                )
                discovered, _, _, _ = await asyncio.to_thread(
                    self.repository.observe, DiscoveryMethod.LINK, claim.url, candidates,
                )
        outcome = await asyncio.to_thread(
            self.repository.complete, claim, result, archive, canonical_hint=canonical_hint,
        )
        return replace(outcome, discovered=discovered)

    @staticmethod
    def _parse_page(parser: PageLinks, body: bytes) -> None:
        parser.feed(body.decode("utf-8", errors="replace"))
        parser.close()
