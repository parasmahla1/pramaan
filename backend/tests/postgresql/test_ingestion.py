import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.ingestion.config import CrawlerSettings
from app.ingestion.contracts import (
    ContentKind, DiscoveredURL, DiscoveryMethod, Failure, FetchResult, utcnow,
)
from app.ingestion.fetcher import Fetcher
from app.ingestion.repository import Repository
from app.ingestion.service import Ingestion
from app.ingestion.storage import LocalRawStorage
from app.models import (
    CrawlAttempt, CrawlJob, DiscoveryFetch, DocumentChunk, DocumentVersion,
    SourceDocument, URLDiscoveryRecord,
)


def repository(engine, retries=2):
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    return Repository(sessions, retries=retries, lease_seconds=60)


def register(repo, url):
    return repo.observe(DiscoveryMethod.SEED, url, [
        DiscoveredURL(url, url, url, DiscoveryMethod.SEED, 0, "general", 50),
    ])[3]


def test_atomic_claims_recovery_retry_exhaustion_and_explicit_requeue(migrated_engine):
    repo = repository(migrated_engine, retries=1)
    first = register(repo, "https://claim.example/first")
    second = register(repo, "https://claim.example/second")
    assert first == register(repo, "https://claim.example/first")
    with ThreadPoolExecutor(2) as workers:
        claims = list(workers.map(lambda _: repo.claim(), range(2)))
    assert {claim.source_id for claim in claims} == {first, second}
    assert repo.claim(first) is None
    with repo.sessions.begin() as session:
        session.execute(update(CrawlJob).where(
            CrawlJob.id == claims[0].job_id,
        ).values(lease_expires_at=utcnow() - timedelta(seconds=1)))
    assert repo.recover(10) == 1
    recovered = repo.claim(claims[0].source_id)
    assert recovered.job_id == claims[0].job_id and recovered.worker_id != claims[0].worker_id
    timeout = FetchResult(
        recovered.url, recovered.url, None, 4, utcnow(), failure=Failure.TIMEOUT,
    )
    assert repo.complete(claims[0], timeout, None).outcome == "lease_lost"
    assert repo.complete(recovered, timeout, None).outcome == "failed"
    assert repo.schedule_failed(10, dry_run=True) >= 1
    assert repo.schedule_failed(10) >= 1
    with repo.sessions() as session:
        history = list(session.scalars(select(CrawlAttempt).where(
            CrawlAttempt.crawl_job_id == recovered.job_id,
        ).order_by(CrawlAttempt.number)))
        assert [attempt.failure for attempt in history] == [Failure.INTERRUPTED, Failure.TIMEOUT]
        assert session.scalar(select(func.count()).select_from(CrawlJob).where(
            CrawlJob.source_document_id == recovered.source_id, CrawlJob.status == "queued",
        )) == 1


def test_crawl_retries_honor_retry_after_and_refresh_is_idempotent(migrated_engine):
    repo = repository(migrated_engine)
    source = register(repo, "https://retry.example/stale")
    claim = repo.claim(source)
    until = utcnow() + timedelta(minutes=3)
    result = FetchResult(claim.url, claim.url, 429, 10, utcnow(), failure=Failure.HTTP_RETRY, retry_after=until)
    assert repo.complete(claim, result, None).outcome == "queued"
    assert repo.claim(source) is None
    with repo.sessions.begin() as session:
        job = session.get(CrawlJob, claim.job_id)
        assert job.scheduled_at == until
        job.scheduled_at = utcnow() - timedelta(seconds=1)
    retry = repo.claim(source)
    denied = replace(result, status=403, failure=Failure.HTTP_DENIED, retry_after=None)
    assert repo.complete(retry, denied, None).outcome == "failed"
    with repo.sessions.begin() as session:
        denied_source = session.get(SourceDocument, source)
        assert denied_source.status == "unavailable"
        denied_source.last_crawled_at = utcnow() - timedelta(days=2)
    repo.schedule_failed(50)
    repo.schedule_refresh(50, 24)
    assert repo.claim(source) is None
    with repo.sessions.begin() as session:
        # Simulate an operator returning the source to the approved scope.
        session.get(SourceDocument, source).status = "discovered"
    assert repo.schedule_refresh(50, 24) >= 1
    with repo.sessions() as session:
        assert session.scalar(select(func.count()).select_from(DocumentVersion).where(
            DocumentVersion.source_document_id == source,
        )) == 0
        assert session.scalar(select(func.count()).select_from(CrawlJob).where(
            CrawlJob.source_document_id == source, CrawlJob.status == "queued",
        )) == 1
    repo.schedule_refresh(50, 24)
    with repo.sessions() as session:
        assert session.scalar(select(func.count()).select_from(CrawlJob).where(
            CrawlJob.source_document_id == source, CrawlJob.status == "queued",
        )) == 1


def test_raw_version_rollback_processing_state_and_immutable_extraction(migrated_engine, tmp_path):
    repo = repository(migrated_engine)
    source = register(repo, "https://archive.example/recover")
    claim = repo.claim(source)
    storage = LocalRawStorage(tmp_path)
    body = b"<html>Archive fixture</html>"
    digest = sha256(body).hexdigest()
    archive = storage.save(ContentKind.HTML, body, digest)
    fetched = FetchResult(
        claim.url, claim.url, 200, 10, utcnow(), ContentKind.HTML, "text/html",
        body=body, sha256=digest, size=len(body),
    )
    with pytest.raises(IntegrityError):
        repo.complete(claim, fetched, replace(archive, size=-1))
    with repo.sessions() as session:
        assert session.get(CrawlJob, claim.job_id).status == "running"
        assert repo._latest(session, source) is None
    result = repo.complete(claim, fetched, archive)
    assert result.change == "new"
    repo.observe(DiscoveryMethod.SEED, claim.url, [
        DiscoveredURL(claim.url, claim.url, claim.url, DiscoveryMethod.SEED, 0, "general", 50),
    ], target=True)
    repeat = repo.complete(repo.claim(source), fetched, replace(archive, existed=True))
    assert repeat.change == "unchanged"
    assert repeat.version_id == result.version_id
    with repo.sessions() as session:
        raw = session.get(DocumentVersion, result.version_id)
        assert raw.extracted_text is None
        assert raw.raw_sha256 == digest
        assert session.scalar(DocumentVersion.current(source)) is None
    with pytest.raises(IntegrityError, match="Source version must be extracted"), repo.sessions.begin() as session:
        session.add(DocumentChunk(
            document_version_id=result.version_id, chunk_index=0, content="x", content_hash="fixture",
        ))
    with repo.sessions.begin() as session:
        raw = session.get(DocumentVersion, result.version_id)
        raw.extracted_text = "example text"
        raw.content_hash = "normalized"
        raw.extractor_version = "fixture"
        raw.processing_status = "ready"
    with pytest.raises(IntegrityError, match="Historical fields are immutable"), repo.sessions.begin() as session:
        session.get(DocumentVersion, result.version_id).extracted_text = "changed"
    with repo.sessions() as session:
        assert session.scalar(DocumentVersion.current(source)).extracted_text == "example text"


@pytest.fixture
def website():
    homepage = b"""<!doctype html><html><body>
      <a href="/savings">Savings</a><a href="/card">Credit card</a>
      <a href="/cycle">Cycle</a><a href="/restricted">Restricted</a>
      <a href="https://external.example/rejected">External</a>
      <a href="/redirect">Redirect</a><a href="/rate-limit">Rate limited</a>
    </body></html>"""
    llms = b"""## Preferred references
    - [Savings Account](/savings) - Test description
    - [Fee schedule](/fees.pdf)
    - https://fixture.example/savings?utm_source=fixture
    - https://outside.example/rejected
    """
    pages = {
        "/robots.txt": ("text/plain", b"User-agent: PramaanResearchCrawler\nDisallow: /restricted\nSitemap: https://fixture.example/sitemap-index.xml"),
        "/llms.txt": ("text/markdown", llms),
        "/sitemap-index.xml": ("application/xml", b"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap><loc>/sitemap.xml</loc></sitemap><sitemap><loc>/nested.xml</loc></sitemap>
          <sitemap><loc>/blog-sitemap.xml</loc></sitemap></sitemapindex>"""),
        "/nested.xml": ("application/xml", b"<sitemapindex><sitemap><loc>/sitemap-index.xml</loc></sitemap><sitemap><loc>/sitemap.xml</loc></sitemap><sitemap><loc>/too-deep.xml</loc></sitemap></sitemapindex>"),
        "/sitemap.xml": ("application/xml", b"<urlset><url><loc>/savings</loc><lastmod>2026-12-01</lastmod></url><url><loc>/duplicate</loc></url><url><loc/></url><url><loc>https://evil.example/</loc></url></urlset>"),
        "/blog-sitemap.xml": ("application/xml", b"<urlset><url><loc>/blog/article</loc></url></urlset>"),
        "/": ("text/html", homepage),
        "/savings": ("text/html", b"""<!doctype html><html><base href="/savings/">
          <a href="detail">Details</a><a href="eligibility">Eligibility</a><a href="/fees.pdf">Fees</a>
          <link rel="canonical" href="https://outside.example/wrong">
        </html>"""),
        "/card": ("text/html", b"<!doctype html><html><a href='/terms'>Terms</a></html>"),
        "/duplicate": ("text/html", homepage),
        "/fees.pdf": ("application/pdf", b"%PDF-1.7\nSynthetic PDF payload\n%%EOF"),
        "/cycle": ("text/html", b"<!doctype html><html><a href='/'>Homepage</a></html>"),
        "/blog/article": ("text/html", b"<!doctype html><html>Fixture blog</html>"),
        "/terms": ("text/html", b"<!doctype html><html>Fixture terms</html>"),
        "/savings/detail": ("text/html", b"<!doctype html><html>Fixture detail</html>"),
        "/savings/eligibility": ("text/html", b"<!doctype html><html>Fixture eligibility</html>"),
    }
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            requests.append(path)
            if path == "/rate-limit":
                self.send_response(429)
                self.send_header("Retry-After", "1")
            elif path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/terms")
            elif path not in pages:
                self.send_response(404)
            else:
                mime, body = pages[path]
                etag = '"' + sha256(body).hexdigest() + '"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, pages, requests
        finally:
            server.shutdown()
            thread.join(timeout=5)


class FixtureTransport(httpx.AsyncBaseTransport):
    """Test-only loopback transport. Production resolution rejects this peer."""

    def __init__(self, port):
        self.port = port
        self.transport = httpx.AsyncHTTPTransport(trust_env=False)

    async def handle_async_request(self, request):
        assert request.url.host == "fixture.example"
        loopback = request.url.copy_with(scheme="http", host="127.0.0.1", port=self.port)
        return await self.transport.handle_async_request(httpx.Request(
            request.method, loopback, headers=request.headers, extensions=request.extensions,
        ))

    async def aclose(self):
        await self.transport.aclose()


def test_controlled_website_discovery_and_version_history(
    temporary_database, migration_config, tmp_path, website,
):
    from alembic import command

    port, pages, requests = website
    settings = CrawlerSettings(
        allowed_domains=["fixture.example"], seed_urls=["https://fixture.example/"],
        llms_txt_url="https://fixture.example/llms.txt",
        sitemap_urls=["https://fixture.example/sitemap-index.xml", "https://fixture.example/sitemap.xml",
                      "https://fixture.example/blog-sitemap.xml", "https://fixture.example/missing.xml"],
        max_sitemap_depth=1, min_request_interval_seconds=0.1, storage_path=tmp_path,
        max_depth=1, request_timeout_seconds=5,
    )

    with temporary_database() as engine:
        with engine.connect() as connection:
            command.upgrade(migration_config(connection), "head")
        repo = repository(engine)
        storage = LocalRawStorage(tmp_path)

        async def run():
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                ingestion = Ingestion(settings, repo, storage, fetcher)
                discovered = await ingestion.discover("all")
                assert discovered["sitemaps"] == 4
                assert discovered["duplicates"] >= 2
                assert discovered["sources"]["https://fixture.example/missing.xml"]["http_status"] == 404
                assert discovered["rejected"]["disallowed:sitemap_depth"] == 1
                assert "/savings" not in requests
                assert requests.count("/sitemap.xml") == 1

                crawl = await ingestion.crawl(100)
                assert crawl["outcomes"]["succeeded"] >= 8
                assert "/restricted" not in requests
                assert "/savings/detail" in requests
                assert "/savings/eligibility" in requests
                assert crawl["recursive_discovery"]["rejected"]["disallowed:robots"] >= 1

            savings = "https://fixture.example/savings"
            await asyncio.sleep(1.1)
            original = pages["/savings"]
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                ingestion = Ingestion(settings, repo, storage, fetcher)
                assert (await ingestion.crawl(8, savings))["changes"] == {"unchanged": 1}
                pages["/savings"] = "text/html", b"<!doctype html><html>Changed synthetic fixture</html>"
                assert (await ingestion.crawl(8, savings))["changes"] == {"changed": 1}
                pages["/savings"] = original
                assert (await ingestion.crawl(8, savings))["changes"] == {"changed": 1}
                pages["/llms.txt"] = "text/markdown", b"## Preferred sources\n- [New](/new-doc)\n"
                refreshed = await ingestion.discover("llms_txt")
                assert refreshed["sources"]["https://fixture.example/llms.txt"]["removed"] == 2
                assert refreshed["sources"]["https://fixture.example/llms.txt"]["added"] == 1
                pages.pop("/llms.txt")
                fallback = await ingestion.discover("all")
                assert fallback["sources"]["https://fixture.example/llms.txt"]["http_status"] == 404
                assert fallback["sitemaps"] == 4

        asyncio.run(run())
        with repo.sessions() as session:
            savings_doc = session.scalar(select(SourceDocument).where(SourceDocument.canonical_url == "https://fixture.example/savings"))
            versions = session.scalars(select(DocumentVersion).where(
                DocumentVersion.source_document_id == savings_doc.id,
            ).order_by(DocumentVersion.version_number)).all()
            assert [v.version_number for v in versions] == [1, 2, 3]
            assert versions[0].raw_sha256 == versions[2].raw_sha256 != versions[1].raw_sha256
            assert versions[0].storage_uri == versions[2].storage_uri
            assert versions[0].canonical_hint is None
            assert storage.read(versions[0].storage_uri) == pages["/savings"][1]
            assert all(item.extracted_text is None for item in versions)
            attempts = session.scalars(select(CrawlAttempt).join(CrawlJob).where(
                CrawlJob.source_document_id == savings_doc.id,
            )).all()
            assert any(attempt.http_status == 304 for attempt in attempts)
            assert savings_doc.etag
            observations = session.scalars(select(URLDiscoveryRecord).where(
                URLDiscoveryRecord.source_document_id == savings_doc.id,
            )).all()
            assert {item.method for item in observations} == {"llms_txt", "sitemap", "link", "seed"}
            assert next(item for item in observations if item.method == "llms_txt").removed_at is not None
            assert session.scalar(select(func.count()).select_from(DiscoveryFetch).where(
                DiscoveryFetch.method == DiscoveryMethod.LLMS_TXT,
            )) == 3
            assert session.scalar(select(func.count()).select_from(DocumentVersion).join(SourceDocument).where(
                SourceDocument.document_type == "pdf",
            )) == 1
        assert repo.status()["versions"]["extracted"] == 0
        assert repo.status()["deduplicated_page_downloads"] >= 2
        assert repo.inventory(2, 0)
