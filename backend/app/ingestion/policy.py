"""Normalize public URL identities and enforce scope before each request."""
import ipaddress
import re
from pathlib import PurePosixPath
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit

HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
DEFAULT_BLOCKED = (
    "/login", "/logout", "/auth", "/signin", "/sso", "/session", "/portal",
    "/netbanking", "/internet-banking", "/online-banking", "/transaction",
    "/account/login", "/customer-portal", "/apply-now", "/payment", "/api",
)
STATIC_SUFFIXES = {
    ".js", ".css", ".jpg", ".jpeg", ".png", ".svg", ".gif", ".webp", ".ico",
    ".avif", ".mp4", ".mp3", ".webm", ".woff", ".woff2", ".ttf", ".zip",
    ".exe", ".dmg", ".apk", ".rar", ".tar", ".bin",
}
TRACKING = {"gclid", "fbclid", "msclkid", "dclid", "_ga", "_gl"}
SENSITIVE_QUERY = {
    "token", "access_token", "id_token", "session", "sessionid", "session_id",
    "password", "otp", "authorization", "account_number", "customer_id", "signature",
    "sig", "jwt", "api_key", "code", "state",
}
UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


class URLRejected(ValueError):
    def __init__(self, reason: str, *, invalid: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.invalid = invalid


def normalize_host(value: str) -> str:
    try:
        host = value.lower().rstrip(".").encode("idna").decode("ascii")
        ipaddress.ip_address(host)
    except UnicodeError:
        raise ValueError("invalid hostname") from None
    except ValueError:
        if HOST.fullmatch(host) and not host.endswith((".localhost", ".local", ".internal")):
            if not host.rsplit(".", 1)[1].isdigit():
                return host
    raise ValueError("expected an explicit public DNS hostname")


def normalize_url(value: str, base: str | None = None, *, query_limit: int = 8) -> str:
    value = value.strip()
    if (
        not value or value.startswith("#") or len(value) > 2000
        or re.search(r"[\x00-\x20\x7f\\]", value)
        or re.search(r"%(?![0-9a-fA-F]{2})", value)
    ):
        raise URLRejected("malformed_url", invalid=True)
    try:
        parts = urlsplit(urljoin(base, value) if base else value)
        if parts.scheme not in ("http", "https"):
            raise URLRejected("unsupported_scheme")
        if parts.username is not None or parts.password is not None:
            raise URLRejected("embedded_credentials")
        if not parts.hostname:
            raise URLRejected("missing_host", invalid=True)
        host = normalize_host(parts.hostname)
        if parts.port not in (None, 443 if parts.scheme == "https" else 80):
            raise URLRejected("unexpected_port")
        path = re.sub(
            r"%([0-9a-fA-F]{2})",
            lambda match: chr(int(match[1], 16)) if chr(int(match[1], 16)) in UNRESERVED
            else "%" + match[1].upper(),
            parts.path or "/",
        )
        segments: list[str] = []
        for segment in path.split("/")[1:]:
            if segment == ".." and segments:
                segments.pop()
            elif segment not in (".", ".."):
                segments.append(segment)
        path = "/" + "/".join(segments)
        if parts.path.endswith(("/.", "/..")) and not path.endswith("/"):
            path += "/"
        # Preserve query order and repeated keys, which can affect server behavior.
        query = []
        for parameter in parts.query.split("&") if parts.query else []:
            parsed = parse_qsl(parameter, keep_blank_values=True, max_num_fields=1)
            key = parsed[0][0].casefold() if parsed else ""
            if key in SENSITIVE_QUERY or key.startswith("x-amz-"):
                raise URLRejected("sensitive_query")
            if not (key.startswith("utm_") or key in TRACKING):
                query.append(quote(parameter, safe="%!$'()*+,/:;=?@[]~"))
        if len(query) > query_limit:
            raise URLRejected("query_limit")
        normalized = urlunsplit((
            parts.scheme, host, quote(path, safe="/%:@!$&'()*+,;=-._~"),
            "&".join(query), "",
        ))
        if len(normalized) > 2000:
            raise URLRejected("url_too_long", invalid=True)
        return normalized
    except URLRejected:
        raise
    except ValueError:
        raise URLRejected("invalid_destination", invalid=True) from None


class CrawlPolicy:
    def __init__(
        self, hosts: list[str], *, include: list[str] | None = None,
        exclude: list[str] | None = None, include_blogs: bool = True, query_limit: int = 8,
    ):
        self.hosts = frozenset(hosts)
        self.include = tuple(prefix.casefold() for prefix in include or ())
        self.exclude = DEFAULT_BLOCKED + tuple(prefix.casefold() for prefix in exclude or ())
        self.include_blogs = include_blogs
        self.query_limit = query_limit

    def url(self, value: str, base: str | None = None, *, auxiliary: bool = False) -> str:
        url = normalize_url(value, base, query_limit=self.query_limit)
        parts = urlsplit(url)
        if parts.hostname not in self.hosts:
            raise URLRejected("unapproved_host")
        # Reject ambiguous encodings instead of allowing an origin to decode them twice.
        try:
            decoded = unquote(parts.path, errors="strict")
        except UnicodeError:
            raise URLRejected("ambiguous_path", invalid=True) from None
        if re.search(r"[%;\\\x00-\x20\x7f]", decoded) or re.search(r"%2f|%5c|%3b|%3f|%23", parts.path, re.I):
            raise URLRejected("ambiguous_path")
        path = re.sub(r"/+", "/", decoded.casefold())
        segments = path.split("/")
        if any(prefix == path or path.startswith(prefix.rstrip("/") + "/") for prefix in self.exclude):
            raise URLRejected("blocked_path")
        if any(re.split(r"[.;_-]", segment, 1)[0] in {
            "login", "logout", "signin", "sign-in", "auth", "oauth", "netbanking",
            "session", "transaction", "transactions",
        } for segment in segments):
            raise URLRejected("blocked_path")
        if PurePosixPath(path).suffix in STATIC_SUFFIXES:
            raise URLRejected("static_asset")
        if not auxiliary:
            if self.include and not any(path.startswith(prefix) for prefix in self.include):
                raise URLRejected("outside_included_paths")
            if not self.include_blogs and any(part in {"blog", "blogs"} for part in segments):
                raise URLRejected("blogs_disabled")
            if path in ("/robots.txt", "/llms.txt") or path.endswith((".xml", ".xml.gz")):
                raise URLRejected("discovery_resource")
        return url
