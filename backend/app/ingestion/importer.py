"""Import an explicitly authorized local HTML or PDF snapshot."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from app.ingestion.config import CrawlerSettings
from app.ingestion.contracts import ContentKind, utcnow
from app.ingestion.fetcher import classify
from app.ingestion.repository import Repository
from app.ingestion.storage import LocalRawStorage


@dataclass(frozen=True)
class ImportResult:
    source_id: str
    version_id: str
    version_number: int
    source_url: str
    content_type: str
    sha256: str
    size: int
    archive: str
    archive_reused: bool
    acquired_at: str


def import_authorized_file(
    settings: CrawlerSettings,
    repository: Repository,
    storage: LocalRawStorage,
    path: Path,
    source_url: str,
) -> ImportResult:
    canonical_url = settings.policy().url(source_url)
    resolved_path = path.expanduser().resolve(strict=True)
    if not resolved_path.is_file():
        raise ValueError("import path must be a regular file")
    content_type = {".html": "text/html", ".htm": "text/html", ".pdf": "application/pdf"}.get(
        resolved_path.suffix.lower()
    )
    if content_type is None:
        raise ValueError("only .html, .htm, and .pdf files can be imported")
    with resolved_path.open("rb") as document:
        body = document.read(settings.max_response_bytes + 1)
    if len(body) > settings.max_response_bytes:
        raise ValueError("local document exceeds CRAWLER_MAX_RESPONSE_BYTES")
    kind = classify(content_type, body, "page")
    if kind not in {ContentKind.HTML, ContentKind.PDF}:
        raise ValueError("file bytes do not match a supported HTML or PDF document")

    digest = sha256(body).hexdigest()
    archive = storage.save(kind, body, digest)
    acquired_at = utcnow()
    source_id, version_id, version_number, acquired_at = repository.import_authorized_file(
        canonical_url=canonical_url,
        original_url=source_url,
        content_type=content_type,
        kind=kind,
        sha256=digest,
        size=len(body),
        storage_uri=archive.reference,
        acquired_at=acquired_at,
    )
    return ImportResult(
        source_id=str(source_id),
        version_id=str(version_id),
        version_number=version_number,
        source_url=source_url,
        content_type=content_type,
        sha256=digest,
        size=len(body),
        archive=archive.reference,
        archive_reused=archive.existed,
        acquired_at=acquired_at.isoformat(),
    )
