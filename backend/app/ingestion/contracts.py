from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DiscoveryMethod(StrEnum):
    SEED = "seed"
    LLMS_TXT = "llms_txt"
    SITEMAP = "sitemap"
    LINK = "link"
    ROBOTS = "robots"


class ContentKind(StrEnum):
    HTML = "html"
    PDF = "pdf"
    XML = "xml"
    TEXT = "text"


class Failure(StrEnum):
    BUDGET = "request_budget"
    BLOCKED = "blocked_url"
    ROBOTS_DENIED = "robots_denied"
    ROBOTS_UNAVAILABLE = "robots_unavailable"
    DESTINATION = "nonpublic_destination"
    REDIRECT = "invalid_redirect"
    TIMEOUT = "timeout"
    NETWORK = "network"
    TLS = "tls"
    HTTP_RETRY = "transient_http"
    HTTP_DENIED = "access_denied"
    HTTP_MISSING = "not_found"
    HTTP = "unexpected_http"
    SIZE = "response_too_large"
    UNSUPPORTED = "unsupported_content"
    INVALID_DISCOVERY = "invalid_discovery"
    STORAGE = "archive_error"
    INVALID_304 = "unexpected_not_modified"
    INTERRUPTED = "interrupted"


class Change(StrEnum):
    NEW = "new"
    CHANGED = "changed"
    UNCHANGED = "unchanged"
    TEMPORARY = "temporarily_unavailable"
    REVIEW = "review_required"


@dataclass(frozen=True, slots=True)
class Link:
    url: str
    anchor: str | None = None
    category: str | None = None
    last_modified: datetime | None = None
    description: str | None = None
    preferred: bool = False


@dataclass(frozen=True, slots=True)
class DiscoveredURL:
    original_url: str
    canonical_url: str
    discovery_source_url: str
    method: DiscoveryMethod
    depth: int
    category: str
    priority: int
    parent_url: str | None = None
    anchor: str | None = None
    description: str | None = None
    preferred: bool = False
    last_modified: datetime | None = None
    discovered_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True, slots=True)
class Validators:
    url: str | None = None
    etag: str | None = None
    last_modified: str | None = None


@dataclass(frozen=True, slots=True)
class FetchResult:
    requested_url: str
    final_url: str
    status: int | None
    duration_ms: int
    fetched_at: datetime
    kind: ContentKind | None = None
    content_type: str | None = None
    validators: Validators = field(default_factory=Validators)
    body: bytes | None = field(default=None, repr=False)
    sha256: str | None = None
    size: int | None = None
    failure: Failure | None = None
    retry_after: datetime | None = None
    normalized_url: str | None = None
    request_method: str = "GET"
    redirected: bool = False
    response_headers: dict[str, str] = field(default_factory=dict)
    response_message: str | None = None

    @property
    def error_description(self) -> str | None:
        return self.failure.value.replace("_", " ") if self.failure else None


@dataclass(frozen=True, slots=True)
class ArchiveResult:
    reference: str
    sha256: str
    kind: ContentKind
    size: int
    existed: bool
    archived_at: datetime = field(default_factory=utcnow)


@dataclass(frozen=True, slots=True)
class CrawlResult:
    job_id: UUID
    source_id: UUID
    version_id: UUID | None
    outcome: str
    change: Change | None = None
    discovered: int = 0
    archive: str | None = None
    failure: Failure | None = None
    archived_kind: ContentKind | None = None
    archived_bytes: int = 0
    archive_reused: bool = False
