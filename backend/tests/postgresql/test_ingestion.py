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
      <a href="/redirect">Redirect</a>
      <a href="/missing-document">Missing document</a>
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
        "/sitemap.xml": ("application/xml", b"<urlset><url><loc>/savings</loc><lastmod>2026-12-01</lastmod></url><url><loc>/duplicate</loc></url><url><loc>/missing-document</loc></url><url><loc/></url><url><loc>https://evil.example/</loc></url></urlset>"),
        "/blog-sitemap.xml": ("application/xml", b"<urlset><url><loc>/blog/article</loc></url></urlset>"),
        "/": ("text/html", homepage),
        "/savings": ("text/html", b"""<!doctype html><html><base href="/savings/">
          <a href="detail">Details</a><a href="eligibility">Eligibility</a><a href="/fees.pdf">Fees</a>
          <a href="/redirect">Redirect</a><a href="/missing-document">Missing document</a>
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
        "/denied": ("text/html", b"<!doctype html><html>Authorized fixture content</html>"),
        "/pending": ("text/html", b"<!doctype html><html>Pending fixture content</html>"),
    }
    requests = []
    denied = {"enabled": True}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            requests.append(path)
            if path == "/denied" and denied["enabled"]:
                body = (
                    b"<!doctype html><html><title>Access denied</title>"
                    b"<p>Request blocked. token=fixture-secret-value</p></html>"
                )
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("X-Request-ID", "synthetic-denial-id")
                self.send_header("Set-Cookie", "must-not-be-persisted=secret")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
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
            yield server.server_port, pages, requests, denied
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

    port, pages, requests, denied_state = website
    assert denied_state["enabled"] is True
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
                assert "/redirect" in requests and "/terms" in requests
                assert "/missing-document" in requests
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
        rate_limit_url = "https://fixture.example/rate-limit"

        async def run_rate_limit():
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                return await fetcher.fetch(rate_limit_url)

        rate_limited = asyncio.run(run_rate_limit())
        assert rate_limited.failure == Failure.HTTP_RETRY
        assert rate_limited.status == 429
        assert "/rate-limit" in requests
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
            assert session.scalar(select(func.count()).select_from(CrawlAttempt).where(
                CrawlAttempt.http_status == 404,
            )) >= 1
            assert session.scalar(select(func.count()).select_from(CrawlAttempt).where(
                CrawlAttempt.redirected.is_(True),
            )) >= 1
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
            pdf_source = session.scalar(select(SourceDocument).where(
                SourceDocument.canonical_url == "https://fixture.example/fees.pdf",
            ))
            pdf_version = session.scalar(select(DocumentVersion).where(
                DocumentVersion.source_document_id == pdf_source.id,
            ))
            assert pdf_version.raw_sha256 == sha256(pages["/fees.pdf"][1]).hexdigest()
            assert storage.read(pdf_version.storage_uri) == pages["/fees.pdf"][1]
            redirect_source = session.scalar(select(SourceDocument).where(
                SourceDocument.canonical_url == "https://fixture.example/redirect",
            ))
            redirect_attempt = session.scalar(select(CrawlAttempt).join(CrawlJob).where(
                CrawlJob.source_document_id == redirect_source.id,
                CrawlAttempt.redirected.is_(True),
            ))
            assert redirect_attempt.final_url == "https://fixture.example/terms"
        assert repo.status()["versions"]["extracted"] == 0
        assert repo.status()["deduplicated_page_downloads"] >= 2
        assert repo.inventory(2, 0)


def test_access_denial_pauses_queue_and_requires_authorized_resume(
    temporary_database, migration_config, tmp_path, website,
):
    from alembic import command
    from sqlalchemy import select

    from app.models import CrawlerHostControl

    port, pages, requests, denied = website
    assert pages["/denied"][0] == "text/html"
    settings = CrawlerSettings(
        allowed_domains=["fixture.example"], seed_urls=["https://fixture.example/"],
        sitemap_enabled=False, llms_txt_enabled=False, concurrency=1,
        min_request_interval_seconds=0.1, request_timeout_seconds=5,
        storage_path=tmp_path,
    )

    with temporary_database() as engine:
        with engine.connect() as connection:
            command.upgrade(migration_config(connection), "head")
        repo = repository(engine)
        denied_url = "https://fixture.example/denied"
        pending_url = "https://fixture.example/pending"
        repo.observe(DiscoveryMethod.SEED, denied_url, [
            DiscoveredURL(denied_url, denied_url, denied_url, DiscoveryMethod.SEED, 0, "general", 100),
        ])
        repo.observe(DiscoveryMethod.SEED, pending_url, [
            DiscoveredURL(pending_url, pending_url, pending_url, DiscoveryMethod.SEED, 0, "general", 10),
        ])
        storage = LocalRawStorage(tmp_path)

        async def run_denied_batch():
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                ingestion = Ingestion(settings, repo, storage, fetcher)
                report = await ingestion.crawl(5)
                return report

        report = asyncio.run(run_denied_batch())
        assert report["failure_reasons"] == {"access_denied": 1}
        assert report["queue_size"] == 1
        assert requests.count("/denied") == 1
        assert "/pending" not in requests

        with repo.sessions() as session:
            control = session.get(CrawlerHostControl, "fixture.example")
            assert control is not None and control.is_paused
            denied_source = session.scalar(select(SourceDocument).where(
                SourceDocument.canonical_url == denied_url,
            ))
            failed_job = session.scalar(select(CrawlJob).where(
                CrawlJob.source_document_id == denied_source.id,
                CrawlJob.failure_category == Failure.HTTP_DENIED,
            ))
            attempt = session.scalar(select(CrawlAttempt).where(
                CrawlAttempt.crawl_job_id == failed_job.id,
            ))
            assert failed_job.status == "failed"
            assert "administrator confirmation" in failed_job.failure_message
            assert attempt.request_method == "GET"
            assert attempt.normalized_url == denied_url
            assert attempt.final_url == denied_url
            assert attempt.redirected is False
            assert attempt.http_status == 403
            assert attempt.content_type == "text/html"
            assert attempt.response_headers["x-request-id"] == "synthetic-denial-id"
            assert "set-cookie" not in attempt.response_headers
            assert "fixture-secret-value" not in attempt.response_message
            assert session.scalar(select(func.count()).select_from(DocumentVersion)) == 0
        readiness = repo.readiness_report()
        assert readiness["discovered_url_count"] == 2
        assert readiness["pending_jobs"] == 1
        assert readiness["successful_fetch_count"] == 0
        assert readiness["access_denied_count"] == 1
        assert readiness["archived_document_count"] == 0
        assert readiness["version_count"] == 0
        assert readiness["affected_hosts"] == [{
            "host": "fixture.example", "access_denied_count": 1,
        }]

        before_paused_run = len(requests)

        async def run_while_paused():
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                ingestion = Ingestion(settings, repo, storage, fetcher)
                await ingestion.load_host_pauses()
                return await ingestion.crawl(1)

        paused_report = asyncio.run(run_while_paused())
        assert paused_report["page_requests"] == 0
        assert paused_report["queue_size"] == 1
        assert paused_report["access_paused_jobs"] == {"fixture.example": 1}
        assert len(requests) == before_paused_run

        with pytest.raises(ValueError, match="administrator confirmation"):
            repo.resume_access("fixture.example", authorized=False)
        denied["enabled"] = False
        assert repo.resume_access("fixture.example", authorized=True) == 1
        assert repo.paused_access_hosts() == []

        async def run_authorized_retry():
            async with Fetcher(settings, transport=FixtureTransport(port)) as fetcher:
                ingestion = Ingestion(settings, repo, storage, fetcher)
                await ingestion.load_host_pauses()
                return await ingestion.crawl(1, denied_url)

        recovered = asyncio.run(run_authorized_retry())
        assert recovered["outcomes"] == {"succeeded": 1}
        assert requests.count("/denied") == 2
        assert "/pending" not in requests
        with repo.sessions() as session:
            source = session.scalar(select(SourceDocument).where(
                SourceDocument.canonical_url == denied_url,
            ))
            versions = session.scalars(select(DocumentVersion).where(
                DocumentVersion.source_document_id == source.id,
            )).all()
            jobs = session.scalars(select(CrawlJob).where(
                CrawlJob.source_document_id == source.id,
            ).order_by(CrawlJob.created_at)).all()
            assert len(versions) == 1
            assert versions[0].acquisition_method == "live_crawl"
            assert len(jobs) == 2
            assert jobs[0].status == "failed"
            assert jobs[1].status == "succeeded"
            assert session.scalar(select(func.count()).select_from(CrawlJob).where(
                CrawlJob.status == "queued",
            )) == 1


def test_authorized_file_import_records_provenance_without_live_crawl(
    temporary_database, migration_config, tmp_path,
):
    from alembic import command
    from sqlalchemy import select

    from app.ingestion.importer import import_authorized_file
    from app.models import CrawlJob

    settings = CrawlerSettings(
        allowed_domains=["fixture.example"], seed_urls=["https://fixture.example/"],
        sitemap_enabled=False, llms_txt_enabled=False, storage_path=tmp_path,
    )
    source_url = "https://fixture.example/disclosures/official.html"
    local_file = tmp_path / "official.html"
    content = b"<!doctype html><html><body>Approved local snapshot</body></html>"
    local_file.write_bytes(content)

    with temporary_database() as engine:
        with engine.connect() as connection:
            command.upgrade(migration_config(connection), "head")
        repo = repository(engine)
        storage = LocalRawStorage(tmp_path / "archive")
        first = import_authorized_file(settings, repo, storage, local_file, source_url)
        second = import_authorized_file(settings, repo, storage, local_file, source_url)
        invalid_pdf = tmp_path / "not-a-pdf.pdf"
        invalid_pdf.write_bytes(content)
        with pytest.raises(ValueError, match="bytes do not match"):
            import_authorized_file(
                settings, repo, storage, invalid_pdf,
                "https://fixture.example/disclosures/not-a-pdf.pdf",
            )

        assert first.source_id == second.source_id
        assert first.version_id == second.version_id
        assert first.version_number == second.version_number == 1
        assert first.acquired_at == second.acquired_at
        assert first.sha256 == second.sha256 == sha256(content).hexdigest()
        assert storage.read(first.archive) == content
        with repo.sessions() as session:
            source = session.get(SourceDocument, first.source_id)
            versions = session.scalars(select(DocumentVersion).where(
                DocumentVersion.source_document_id == first.source_id,
            ).order_by(DocumentVersion.version_number)).all()
            assert source.canonical_url == source_url
            assert source.original_url == source_url
            assert source.status == "discovered"
            assert len(versions) == 1
            assert all(item.http_status is None and item.crawled_at is None for item in versions)
            assert all(item.acquisition_method == "authorized_file_import" for item in versions)
            assert all(item.acquisition_source_url == source_url for item in versions)
            assert all(item.raw_sha256 == first.sha256 for item in versions)
            assert session.scalar(select(func.count()).select_from(CrawlJob)) == 0

        # Older installations may have retained a validator alongside a local import.
        with repo.sessions.begin() as session:
            source = session.get(SourceDocument, first.source_id)
            source.validator_url = source_url
            source.etag = '"old-live-version"'
        source_id = register(repo, source_url)
        claim = repo.claim(source_id)
        assert claim.validators.etag is None
        response = FetchResult(source_url, source_url, 304, 10, utcnow())
        outcome = repo.complete(claim, response, None)
        assert outcome.failure == Failure.INVALID_304 and outcome.version_id is None


def test_redirect_denial_pauses_actual_host_and_preserves_waiting_jobs(migrated_engine):
    repo = repository(migrated_engine)
    redirected = register(repo, "https://redirect-a.example/go")
    waiting = register(repo, "https://redirect-a.example/another")
    unrelated = register(repo, "https://redirect-a.example/allowed")
    blocked = register(repo, "https://redirect-b.example/pending")
    result_url = "https://redirect-b.example/restricted"
    claim = repo.claim(redirected)
    assert repo.complete(claim, FetchResult(
        claim.url, result_url, 403, 10, utcnow(), failure=Failure.HTTP_DENIED, redirected=True,
    ), None).outcome == "failed"
    assert "redirect-b.example" in repo.paused_access_hosts()
    assert "redirect-a.example" not in repo.paused_access_hosts()
    assert repo.claim(blocked) is None
    assert repo.claim(unrelated) is not None

    claim = repo.claim(waiting)
    assert repo.complete(claim, FetchResult(
        claim.url, result_url, None, 10, utcnow(), failure=Failure.HTTP_DENIED, redirected=True,
    ), None).outcome == "queued"
    assert repo.claim(waiting) is None
    assert repo.paused_queued_access_jobs(waiting) == {"redirect-b.example": 1}
    assert repo.resume_access("redirect-b.example", authorized=True) == 1
    assert repo.claim(waiting) is not None
    assert repo.claim(redirected) is not None
