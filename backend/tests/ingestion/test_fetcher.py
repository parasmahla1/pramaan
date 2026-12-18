import asyncio
import socket
from datetime import timedelta

import httpx
import pytest

from app.ingestion.config import CrawlerSettings
from app.ingestion.contracts import ContentKind, Failure, utcnow
from app.ingestion.fetcher import DestinationBlocked, Fetcher, PublicNetworkBackend, retry_after


def settings(**overrides):
    fields = {
        "allowed_domains": ["bank.example"], "seed_urls": ["https://bank.example/"],
        "sitemap_enabled": False, "llms_txt_enabled": False,
        "min_request_interval_seconds": 0.1, "request_timeout_seconds": 2,
    }
    return CrawlerSettings(**(fields | overrides))


def test_fetch_types_redirect_budget_conditional_and_cookie_rejection():
    requests = []

    def answer(request):
        requests.append(request)
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /restricted", headers={"set-cookie": "tracker=1"})
        if path == "/entry":
            return httpx.Response(302, headers={"location": "/pdf"})
        if path == "/pdf":
            if request.headers.get("if-none-match") == '"test"':
                return httpx.Response(304, headers={"etag": '"test"'})
            return httpx.Response(200, headers={
                "content-type": "application/pdf", "etag": '"test"',
            }, content=b"%PDF-1.7\n%%EOF")
        return httpx.Response(200, text="<!doctype html><html>Fixture</html>", headers={"content-type": "text/html"})

    async def run():
        async with Fetcher(settings(), 5, transport=httpx.MockTransport(answer)) as fetcher:
            assert (await fetcher.fetch("https://bank.example/")).kind == ContentKind.HTML
            assert (await fetcher.fetch("https://bank.example/restricted")).failure == Failure.ROBOTS_DENIED
            result = await fetcher.fetch("https://bank.example/entry")
            assert result.kind == ContentKind.PDF
            assert result.final_url == "https://bank.example/pdf"
            assert result.status == 200
            conditional = await fetcher.fetch("https://bank.example/entry", validators=result.validators)
            assert conditional.status == 304 and conditional.failure is None
            assert fetcher.pages.consumed == 5
            assert (await fetcher.fetch("https://bank.example/")).failure == Failure.BUDGET
        assert all("cookie" not in request.headers for request in requests)
        assert "if-none-match" not in requests[-2].headers
        assert requests[-1].headers["if-none-match"] == '"test"'

    asyncio.run(run())


@pytest.mark.parametrize(("path", "response", "failure"), [
    ("/external", httpx.Response(302, headers={"location": "https://external.example/"}), Failure.REDIRECT),
    ("/loop", httpx.Response(301, headers={"location": "/loop"}), Failure.REDIRECT),
    ("/large", httpx.Response(200, content=b"x" * 1025), Failure.SIZE),
    ("/gzip", httpx.Response(200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(b"invalid")), Failure.UNSUPPORTED),
    ("/pdf", httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"invalid"), Failure.UNSUPPORTED),
    ("/conditional", httpx.Response(304), Failure.INVALID_304),
    ("/denied", httpx.Response(403), Failure.HTTP_DENIED),
    ("/gone", httpx.Response(410), Failure.HTTP_MISSING),
])
def test_fetch_rejects_unsafe_or_failed_responses(path, response, failure):
    def answer(request):
        return httpx.Response(404) if request.url.path == "/robots.txt" else response

    async def run():
        async with Fetcher(settings(max_response_bytes=1024), transport=httpx.MockTransport(answer)) as fetcher:
            result = await fetcher.fetch("https://bank.example" + path)
            assert result.failure == failure
            assert fetcher.pages.consumed == 1
            assert fetcher.robots.consumed == 1

    asyncio.run(run())


def test_retry_after_pauses_host_and_robots_failure_prevents_page_fetch():
    def answer(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(429, headers={"retry-after": "30"})

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(answer)) as fetcher:
            first = await fetcher.fetch("https://bank.example/")
            assert first.failure == Failure.HTTP_RETRY
            assert first.retry_after > utcnow() + timedelta(seconds=25)
            paused = await fetcher.fetch("https://bank.example/next")
            assert paused.status is None and paused.retry_after == first.retry_after
            assert fetcher.pages.consumed == 1
        async with Fetcher(settings(), transport=httpx.MockTransport(lambda _: httpx.Response(503))) as fetcher:
            assert (await fetcher.fetch("https://bank.example/")).failure == Failure.ROBOTS_UNAVAILABLE
            assert fetcher.pages.consumed == 0

    asyncio.run(run())
    assert retry_after("invalid", utcnow()) is None


def test_read_timeouts_are_classified():
    def answer(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        raise httpx.ReadTimeout("synthetic timeout")

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(answer)) as fetcher:
            assert (await fetcher.fetch("https://bank.example/")).failure == Failure.TIMEOUT

    asyncio.run(run())


def test_access_denial_diagnostics_are_sanitized_and_not_archived():
    body = (
        b"<html><title>Access denied</title><p>Request blocked. "
        b"token=secret-value and contact ops@example.invalid</p></html>"
        b"&lt;meta http-equiv=&quot;content-security-policy&quot; "
        b"content=&quot;script-src nonce-MDfKn7eAaHv63TJ&quot;&gt;"
        b"&lt;script nonce=&quot;MDfKn7eAaHv63TJ&quot;&gt;"
        b"challenge-script-content&lt;/script&gt;"
        b"&lt;meta content=&quot;truncated-nonce-MDfKn7eAaHv63TJ"
    )
    requests = []

    def answer(request):
        requests.append(request)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(
            403,
            headers={
                "content-type": "text/html; charset=utf-8",
                "server": "Synthetic Origin",
                "via": "fixture-proxy",
                "x-request-id": "fixture-request-123",
                "set-cookie": "must-not-be-recorded=secret",
            },
            content=body,
        )

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(answer)) as fetcher:
            result = await fetcher.fetch("https://bank.example/denied")
            assert result.failure == Failure.HTTP_DENIED
            assert result.status == 403
            assert result.request_method == "GET"
            assert result.normalized_url == "https://bank.example/denied"
            assert result.final_url == result.normalized_url
            assert result.redirected is False
            assert result.kind is None and result.body is None
            assert result.content_type == "text/html"
            assert result.response_headers == {
                "content-type": "text/html; charset=utf-8",
                "server": "Synthetic Origin",
                "via": "fixture-proxy",
                "x-request-id": "fixture-request-123",
            }
            assert result.response_message == "Access denied. Request blocked."
            assert "secret-value" not in result.response_message
            assert "ops@example.invalid" not in result.response_message
            assert "<meta" not in result.response_message
            assert "nonce-" not in result.response_message
            assert "challenge-script-content" not in result.response_message

    asyncio.run(run())
    page_request = next(request for request in requests if request.url.path == "/denied")
    assert page_request.method == "GET"
    assert page_request.headers["accept"].startswith("text/html")
    assert "PramaanResearchCrawler" in page_request.headers["user-agent"]
    assert "set-cookie" not in page_request.headers


def test_mixed_dns_answers_stop_before_opening_any_connection(monkeypatch):
    async def lookup(*args, **kwargs):
        return [(socket.AF_INET, 1, 6, "", ("8.8.8.8", 443)), (socket.AF_INET, 1, 6, "", ("127.0.0.1", 443))]

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
        with pytest.raises(DestinationBlocked):
            await PublicNetworkBackend(frozenset({"bank.example"})).connect_tcp("bank.example", 443)

    asyncio.run(run())


def test_network_backend_dials_vetted_numeric_ip_and_checks_connected_peer(monkeypatch):
    from httpcore._backends.anyio import AnyIOBackend

    calls = []

    class Stream:
        peer = "8.8.8.8"
        closed = False

        def get_extra_info(self, info):
            assert info == "server_addr"
            return self.peer, 443

        async def aclose(self):
            self.closed = True

    stream = Stream()

    async def lookup(host, port, **kwargs):
        assert (host, port) == ("bank.example", 443)
        return [(socket.AF_INET, 1, 6, "", ("8.8.8.8", 443))]

    async def dial(self, host, port, *args):
        calls.append((host, port))
        return stream

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", lookup)
        monkeypatch.setattr(AnyIOBackend, "connect_tcp", dial)
        backend = PublicNetworkBackend(frozenset({"bank.example"}))
        assert await backend.connect_tcp("bank.example", 443) is stream
        assert calls == [("8.8.8.8", 443)]
        stream.peer = "127.0.0.1"
        with pytest.raises(DestinationBlocked):
            await backend.connect_tcp("bank.example", 443)
        assert stream.closed

    asyncio.run(run())


def test_concurrent_workers_and_redirects_share_the_same_request_budget():
    seen = []

    async def answer(request):
        seen.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        await asyncio.sleep(0.02)
        return httpx.Response(302, headers={"location": "/next"})

    async def run():
        async with Fetcher(settings(), 1, transport=httpx.MockTransport(answer)) as fetcher:
            results = await asyncio.gather(
                fetcher.fetch("https://bank.example/page"),
                fetcher.fetch("https://bank.example/other"),
            )
            assert all(result.failure == Failure.BUDGET for result in results)
            assert fetcher.pages.consumed == 1
            assert fetcher.robots.consumed == 1
            assert "/next" not in seen
            assert len(seen) == 2

    asyncio.run(run())


def test_access_denial_stops_waiting_requests_and_preserves_http_evidence():
    paths = []

    async def answer(request):
        paths.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        await asyncio.sleep(0.05)
        return httpx.Response(403, headers={"x-request-id": "fixture"})

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(answer)) as fetcher:
            results = await asyncio.gather(
                fetcher.fetch("https://bank.example/first"),
                fetcher.fetch("https://bank.example/second"),
            )
            assert [result.status for result in results] == [403, None]
            assert all(result.failure == Failure.HTTP_DENIED for result in results)
            assert results[0].response_headers == {"x-request-id": "fixture"}
            assert results[1].response_headers == {}
            assert fetcher.pages.consumed == 1

    asyncio.run(run())
    assert paths == ["/robots.txt", "/first"]


def test_discovery_sends_the_accept_header_for_its_resource_type():
    def answer(request):
        if request.url.path == "/robots.txt":
            assert request.headers["accept"] == "text/plain"
            return httpx.Response(404)
        assert request.headers["accept"].startswith("application/xml")
        return httpx.Response(200, headers={"content-type": "application/xml"}, content=b"<urlset/>")

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(answer)) as fetcher:
            assert (await fetcher.fetch("https://bank.example/sitemap.xml", "sitemap")).kind == ContentKind.XML

    asyncio.run(run())



def test_loaded_access_pause_blocks_all_resource_requests():
    def unexpected(request):
        pytest.fail(f"transport called for {request.url.path} during an access pause")

    async def run():
        async with Fetcher(settings(), transport=httpx.MockTransport(unexpected)) as fetcher:
            fetcher.pause_access("bank.example")
            for purpose, path in (("page", "/"), ("robots", "/robots.txt"), ("sitemap", "/sitemap.xml")):
                result = await fetcher.fetch("https://bank.example" + path, purpose)
                assert result.failure == Failure.HTTP_DENIED and result.status is None
            assert fetcher.pages.consumed + fetcher.robots.consumed + fetcher.discovery.consumed == 0

    asyncio.run(run())
