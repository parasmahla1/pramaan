"""Bounded HTTP transport. Every real socket dials an already vetted IP."""
import asyncio
import hashlib
import html
import ipaddress
import re
import socket
import ssl
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from time import monotonic
from urllib.parse import urlsplit

import httpcore
import httpx
from httpcore._backends.anyio import AnyIOBackend

from app.ingestion.config import CrawlerSettings
from app.ingestion.contracts import ContentKind, Failure, FetchResult, Validators, utcnow
from app.ingestion.policy import CrawlPolicy, URLRejected
from app.ingestion.robots import RobotsRules, rules_from_response

ACCEPT_TYPES = {
    "page": "text/html, application/xhtml+xml, application/pdf, application/octet-stream;q=0.5",
    "sitemap": "application/xml, text/xml, text/plain;q=0.5, application/octet-stream;q=0.5",
    "llms_txt": "text/plain, text/markdown, text/x-markdown",
    "robots": "text/plain",
}
ACCESS_PAUSED_MESSAGE = "Host paused after an access-denied response; administrator confirmation required."

REDIRECT_STATUSES = {301, 302, 303, 307, 308}
RETRY_STATUSES = {408, 429, 500, 502, 503, 504}
HTML_START = re.compile(rb"^(?:\s|<!--.*?-->)*(?:<!doctype\s+html\b|<html\b|<head\b|<body\b)", re.I | re.S)
NAT64_RANGES = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
ETAG = re.compile(r'(?:W/)?"[!#-~]*"')
DIAGNOSTIC_HEADERS = frozenset({
    "content-type", "date", "server", "via", "retry-after", "x-cache", "x-cache-hits",
    "x-served-by", "x-request-id", "x-correlation-id", "cf-ray", "x-amz-cf-id",
    "x-amz-cf-pop", "x-akamai-request-id", "akamai-grn", "x-sucuri-id", "x-azure-ref",
})


class DestinationBlocked(httpcore.ConnectError):
    pass


def public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    effective = (ip.ipv4_mapped or ip) if isinstance(ip, ipaddress.IPv6Address) else ip
    return (
        effective.is_global and not effective.is_multicast and not effective.is_reserved
        and not effective.is_loopback and not effective.is_link_local and not effective.is_unspecified
        and not getattr(ip, "scope_id", None) and not getattr(ip, "sixtofour", None)
        and not getattr(ip, "teredo", None) and not getattr(ip, "is_site_local", False)
        and not any(ip in network for network in NAT64_RANGES)
    )


class PublicNetworkBackend(AnyIOBackend):
    def __init__(self, hosts: frozenset[str]):
        self.hosts = hosts

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if host not in self.hosts or port not in (80, 443):
            raise DestinationBlocked("destination outside scope")
        try:
            async with asyncio.timeout(timeout):
                addresses = await asyncio.get_running_loop().getaddrinfo(
                    host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
                )
                addresses = list(dict.fromkeys(item[4][0] for item in addresses))
                if not addresses or any(not public_address(ip) for ip in addresses):
                    raise DestinationBlocked("DNS returned a nonpublic destination")
                last_error = None
                for address in addresses:
                    try:
                        stream = await super().connect_tcp(
                            address, port, timeout, local_address, socket_options
                        )
                        peer = stream.get_extra_info("server_addr")
                        if (
                            not peer or not public_address(peer[0])
                            or ipaddress.ip_address(peer[0]) != ipaddress.ip_address(address)
                        ):
                            await stream.aclose()
                            raise DestinationBlocked("socket peer differs from validated destination")
                        return stream
                    except DestinationBlocked:
                        raise
                    except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                        last_error = error
                if last_error is not None:
                    raise last_error
        except socket.gaierror as error:
            raise httpcore.ConnectError("DNS lookup failed") from error
        except TimeoutError as error:
            raise httpcore.ConnectTimeout("connection timed out") from error
        raise httpcore.ConnectError("no public destination available")


class RefuseCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False


def public_transport(policy: CrawlPolicy, concurrency: int) -> httpx.AsyncHTTPTransport:
    transport = httpx.AsyncHTTPTransport(
        verify=True, trust_env=False, limits=httpx.Limits(
            max_connections=concurrency, max_keepalive_connections=concurrency
        ),
    )
    # HTTPX has no public network-backend injection point. The pool keeps
    # origin-based TLS/SNI and connection reuse while our backend pins IPs.
    transport._pool._network_backend = PublicNetworkBackend(policy.hosts)
    return transport


@dataclass
class Budget:
    limit: int
    consumed: int = 0

    def take(self) -> bool:
        if self.remaining <= 0:
            return False
        self.consumed += 1
        return True

    @property
    def remaining(self) -> int:
        return self.limit - self.consumed


def _http_date(value: str | None) -> datetime | None:
    if value and len(value) <= 100:
        try:
            date = parsedate_to_datetime(value)
            return date.astimezone(timezone.utc) if date.tzinfo else date.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError, OverflowError):
            pass
    return None


def retry_after(value: str | None, now: datetime) -> datetime | None:
    if value and re.fullmatch(r"[0-9]{1,10}", value):
        return now + timedelta(seconds=int(value))
    if date := _http_date(value):
        return max(now, date)
    return None


def _cache_headers(url: str, headers: httpx.Headers) -> Validators:
    etag = headers.get("etag", "")
    modified = headers.get("last-modified")
    return Validators(
        url, etag if len(etag) <= 512 and ETAG.fullmatch(etag) else None,
        modified if _http_date(modified) else None,
    )


def classify(mime: str, body: bytes, purpose: str) -> ContentKind | None:
    prefix = body[:4096].removeprefix(b"\xef\xbb\xbf").lstrip()
    if purpose == "sitemap":
        if mime in {"application/xml", "text/xml", "application/octet-stream", "text/plain"} and prefix.startswith(b"<"):
            return ContentKind.XML
    elif purpose in ("llms_txt", "robots"):
        if mime in {"text/plain", "text/markdown", "text/x-markdown"} and not prefix.startswith(b"<") and b"\x00" not in body:
            return ContentKind.TEXT
    elif mime in {"application/pdf", "application/octet-stream"} and re.match(rb"^%PDF-[12]\.\d(?:\s|$)", body):
        return ContentKind.PDF
    elif mime in {"text/html", "application/xhtml+xml"} and HTML_START.match(prefix):
        return ContentKind.HTML
    return None


def _safe_response_headers(headers: httpx.Headers) -> dict[str, str]:
    safe: dict[str, str] = {}
    for name in DIAGNOSTIC_HEADERS:
        value = headers.get(name)
        if value:
            clean = "".join(char for char in value if char.isprintable())[:256]
            if clean:
                safe[name] = clean
    return safe


def _sanitize_denial_message(body: bytes, content_type: str) -> str | None:
    if not body or not (
        content_type.startswith(("text/", "application/json", "application/problem+json"))
    ):
        return None
    text = body[:4096].decode("utf-8", errors="replace")
    for _ in range(2):
        text = html.unescape(text)
        text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1\s*>", " ", text)
        text = re.sub(r"<[^>]*>", " ", text)
        text = re.sub(r"<[^>]*$", " ", text)
    # Persist only recognized diagnostic phrases. Arbitrary error pages can
    # include identifiers, credentials or other private text in any format.
    markers = (
        "Access denied", "Request blocked", "Request rejected", "Forbidden",
        "Unauthorized", "Authorization required", "Just a moment",
    )
    normalized = " ".join(text.casefold().split())
    matches = [marker for marker in markers if marker.casefold() in normalized]
    return ". ".join(matches) + "." if matches else None


async def _denial_message(response: httpx.Response, content_type: str) -> str | None:
    if not content_type.startswith(("text/", "application/json", "application/problem+json")):
        return None
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        return None
    body = bytearray()
    try:
        if response.is_stream_consumed:
            body.extend(response.content[:4096])
        else:
            async for chunk in response.aiter_raw():
                body.extend(chunk[:4096 - len(body)])
                break
    except (httpx.RequestError, RuntimeError):
        return None
    return _sanitize_denial_message(bytes(body), content_type)


class Fetcher:
    def __init__(
        self, settings: CrawlerSettings, page_limit: int | None = None, *,
        transport: httpx.AsyncBaseTransport | None = None,
        on_robots: Callable[[FetchResult], Awaitable[None]] | None = None,
    ):
        self.settings = settings
        self.policy = settings.policy()
        self.client = httpx.AsyncClient(
            transport=transport if transport is not None else public_transport(self.policy, settings.concurrency),
            verify=True, trust_env=False, follow_redirects=False, timeout=settings.request_timeout_seconds,
            headers={"User-Agent": settings.user_agent, "Accept-Encoding": "identity"},
            cookies=CookieJar(policy=RefuseCookies()),
        )
        self.pages = Budget(settings.max_pages if page_limit is None else page_limit)
        self.discovery = Budget(settings.max_discovery_requests)
        self.robots = Budget(settings.max_robots_requests)
        self.rules: dict[str, tuple[float, RobotsRules]] = {}
        self.robots_results: list[FetchResult] = []
        self._robots_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._rate_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_start: dict[str, float] = defaultdict(lambda: float("-inf"))
        self._interval: dict[str, float] = defaultdict(lambda: settings.min_request_interval_seconds)
        self._paused_until: dict[str, datetime] = {}
        self._access_paused: set[str] = set()
        self.on_robots = on_robots

    async def __aenter__(self) -> "Fetcher":
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.client.aclose()

    def pause_host(self, url: str, until: datetime) -> None:
        host = urlsplit(url).hostname
        if host in self.policy.hosts:
            self._paused_until[host] = max(until, self._paused_until.get(host, until))

    def pause_access(self, host: str) -> None:
        if host in self.policy.hosts:
            self._access_paused.add(host)

    async def robots_for(self, url: str) -> RobotsRules:
        parts = urlsplit(self.policy.url(url, auxiliary=True))
        origin = f"{parts.scheme}://{parts.netloc}"
        async with self._robots_locks[origin]:
            cached = self.rules.get(origin)
            if cached and cached[0] > monotonic():
                return cached[1]
            result = await self.fetch(origin + "/robots.txt", "robots")
            self.robots_results.append(result)
            rules = rules_from_response(result, self.settings.user_agent)
            self._interval[parts.hostname] = max(self._interval[parts.hostname], rules.min_interval)
            self.rules[origin] = (monotonic() + (60 if rules.status == "unavailable" else 3600), rules)
            if self.on_robots is not None:
                await self.on_robots(result)
            return rules

    async def fetch(
        self, requested: str, purpose: str = "page", validators: Validators = Validators(),
    ) -> FetchResult:
        started = monotonic()
        url = requested
        status: int | None = None
        normalized_url: str | None = None
        redirected = False
        response_headers: dict[str, str] = {}
        response_content_type: str | None = None
        response_message: str | None = None

        def result(**kwargs) -> FetchResult:
            return FetchResult(
                requested, url, status, int((monotonic() - started) * 1000), utcnow(),
                normalized_url=normalized_url, request_method="GET", redirected=redirected,
                response_headers=response_headers, response_message=response_message,
                content_type=response_content_type, **kwargs,
            )

        try:
            async with asyncio.timeout(self.settings.request_timeout_seconds):
                url = self.policy.url(url, auxiliary=purpose != "page")
                normalized_url = url
                initial_host = urlsplit(url).hostname
                seen: set[str] = set()
                for hop in range(self.settings.max_redirects + 1):
                    if url in seen:
                        return result(failure=Failure.REDIRECT)
                    seen.add(url)
                    host = urlsplit(url).hostname
                    status = None
                    response_headers = {}
                    response_content_type = response_message = None
                    if host in self._access_paused:
                        response_message = ACCESS_PAUSED_MESSAGE
                        return result(failure=Failure.HTTP_DENIED)
                    if purpose != "robots":
                        rules = await self.robots_for(url)
                        if not rules.allows(url):
                            failure = Failure.ROBOTS_UNAVAILABLE if rules.status == "unavailable" else Failure.ROBOTS_DENIED
                            return result(failure=failure, retry_after=self._paused_until.get(host))
                    limit = self.pages if purpose == "page" else self.robots if purpose == "robots" else self.discovery
                    async with self._rate_locks[host]:
                        if host in self._access_paused:
                            response_message = ACCESS_PAUSED_MESSAGE
                            return result(failure=Failure.HTTP_DENIED)
                        now = utcnow()
                        if (pause := self._paused_until.get(host)) and pause > now:
                            return result(failure=Failure.HTTP_RETRY, retry_after=pause)
                        wait = self._last_start[host] + self._interval[host] - monotonic()
                        if wait >= self.settings.request_timeout_seconds / 2:
                            return result(failure=Failure.HTTP_RETRY, retry_after=now + timedelta(seconds=wait))
                        if wait > 0:
                            await asyncio.sleep(wait)
                        if not limit.take():
                            return result(failure=Failure.BUDGET)
                        self._last_start[host] = monotonic()

                        request_headers = {"Accept": ACCEPT_TYPES[purpose]}
                        if url == validators.url:
                            if validators.etag:
                                request_headers["If-None-Match"] = validators.etag
                            if validators.last_modified:
                                request_headers["If-Modified-Since"] = validators.last_modified
                        has_validators = any(
                            name in request_headers for name in ("If-None-Match", "If-Modified-Since")
                        )
                        async with self.client.stream("GET", url, headers=request_headers) as response:
                            status = response.status_code
                            response_headers = _safe_response_headers(response.headers)
                            response_content_type = (
                                response.headers.get("content-type", "").split(";", 1)[0].strip().lower() or None
                            )
                            if status in REDIRECT_STATUSES:
                                redirected = True
                                try:
                                    destination = self.policy.url(
                                        response.headers.get("location", ""), url, auxiliary=purpose != "page"
                                    )
                                    if (
                                        hop == self.settings.max_redirects
                                        or (url.startswith("https://") and not destination.startswith("https://"))
                                        or (purpose == "robots" and urlsplit(destination).hostname != initial_host)
                                    ):
                                        return result(failure=Failure.REDIRECT)
                                except URLRejected:
                                    return result(failure=Failure.REDIRECT)
                                url = destination
                                continue
                            if status == 304:
                                return result(
                                    failure=None if has_validators else Failure.INVALID_304,
                                    validators=_cache_headers(url, response.headers),
                                )
                            if status != 200:
                                failure = Failure.HTTP
                                delay = None
                                if status in (401, 403):
                                    if purpose == "page":
                                        self.pause_access(host)
                                    try:
                                        async with asyncio.timeout(1):
                                            response_message = await _denial_message(response, response_content_type or "")
                                    except TimeoutError:
                                        pass
                                if status in RETRY_STATUSES:
                                    failure = Failure.HTTP_RETRY
                                    now = utcnow()
                                    delay = retry_after(response.headers.get("retry-after"), now)
                                    if status in (429, 503):
                                        delay = delay or now + timedelta(seconds=5)
                                    if delay is not None:
                                        self._paused_until[host] = max(delay, self._paused_until.get(host, delay))
                                elif status in (401, 403):
                                    failure = Failure.HTTP_DENIED
                                elif status in (404, 410):
                                    failure = Failure.HTTP_MISSING
                                return result(failure=failure, retry_after=delay)
                            max_bytes = self.settings.max_response_bytes if purpose == "page" else self.settings.max_discovery_bytes
                            if purpose == "robots":
                                max_bytes = min(max_bytes, 512_000)
                            if response.headers.get("content-encoding", "identity").lower() != "identity":
                                return result(failure=Failure.UNSUPPORTED)
                            length = response.headers.get("content-length", "")
                            if length.isascii() and length.isdigit() and (len(length) > 12 or int(length) > max_bytes):
                                return result(failure=Failure.SIZE)
                            raw = bytearray()
                            digest = hashlib.sha256()
                            # MockTransport can provide already buffered response content.
                            if response.is_stream_consumed:
                                raw.extend(response.content)
                                digest.update(raw)
                            else:
                                async for data in response.aiter_raw():
                                    if len(raw) + len(data) > max_bytes:
                                        return result(failure=Failure.SIZE)
                                    raw.extend(data)
                                    digest.update(data)
                            if len(raw) > max_bytes:
                                return result(failure=Failure.SIZE)
                            mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                            response_content_type = mime
                            body = bytes(raw)
                            kind = classify(mime, body, purpose)
                            if kind is None:
                                return result(failure=Failure.UNSUPPORTED)
                            return result(
                                kind=kind, validators=_cache_headers(url, response.headers),
                                body=body, sha256=digest.hexdigest(), size=len(body),
                            )
        except URLRejected:
            return result(failure=Failure.BLOCKED)
        except (TimeoutError, httpx.TimeoutException):
            return result(failure=Failure.HTTP_DENIED if status in (401, 403) else Failure.TIMEOUT)
        except httpx.RequestError as error:
            original: BaseException | None = error
            while original is not None:
                if isinstance(original, DestinationBlocked):
                    return result(failure=Failure.DESTINATION)
                if isinstance(original, ssl.SSLError):
                    return result(failure=Failure.TLS)
                original = original.__cause__
            return result(failure=Failure.NETWORK)
        return result(failure=Failure.REDIRECT)
