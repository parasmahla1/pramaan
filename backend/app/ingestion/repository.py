"""Short PostgreSQL transactions for inventory, writer fencing, and versioning."""
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import uniform
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, exists, extract, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.ingestion.contracts import (
    ArchiveResult, Change, ContentKind, CrawlResult, DiscoveredURL, DiscoveryMethod,
    Failure, FetchResult, Validators, utcnow,
)
from app.models import CrawlAttempt, CrawlJob, DiscoveryFetch, DocumentVersion, SourceDocument, URLDiscoveryRecord
from app.models.crawler_host_control import CrawlerHostControl
from app.models.enums import CrawlJobType, CrawlStatus, DocumentType, SourceStatus

ACTIVE = (CrawlStatus.QUEUED, CrawlStatus.RUNNING)
ACTIVE_INDEX = text("status IN ('queued', 'running') AND source_document_id IS NOT NULL")
TRANSIENT = {Failure.TIMEOUT, Failure.NETWORK, Failure.HTTP_RETRY, Failure.ROBOTS_UNAVAILABLE, Failure.STORAGE}
SKIPPED = {Failure.BLOCKED, Failure.ROBOTS_DENIED, Failure.DESTINATION, Failure.UNSUPPORTED, Failure.SIZE}
RUN_LOCK = 21863039473358404


def _url_host(url):
    return func.lower(func.substring(url, r"(?i)^https?://([^/:?#]+)"))


def _attempted_host():
    return select(_url_host(CrawlAttempt.final_url)).where(
        CrawlAttempt.crawl_job_id == CrawlJob.id,
        CrawlAttempt.number == CrawlJob.attempt_count,
        CrawlAttempt.failure == Failure.HTTP_DENIED,
    ).correlate(CrawlJob).scalar_subquery()


def _access_paused():
    return and_(
        CrawlerHostControl.paused_at.is_not(None),
        or_(
            CrawlerHostControl.resumed_at.is_(None),
            CrawlerHostControl.resumed_at < CrawlerHostControl.paused_at,
        ),
    )


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    source_id: UUID
    worker_id: UUID
    url: str
    original_url: str
    depth: int
    number: int
    validators: Validators
    latest_ref: str | None


class RunAlreadyActive(RuntimeError):
    pass


def _schedule(
    session: Session, source_id: UUID, kind: CrawlJobType, priority: int, depth: int,
) -> bool:
    statement = insert(CrawlJob).values(
        source_document_id=source_id, job_type=kind, priority=priority, discovery_depth=depth,
    ).on_conflict_do_nothing(index_elements=[CrawlJob.source_document_id], index_where=ACTIVE_INDEX)
    return session.scalar(statement.returning(CrawlJob.id)) is not None


class Repository:
    def __init__(self, sessions: sessionmaker[Session], *, retries: int, lease_seconds: int):
        self.sessions = sessions
        self.retries = retries
        self.lease_seconds = lease_seconds

    @contextmanager
    def network_run(self) -> Iterator[None]:
        # A session lock serializes live CLI runs. The connection stays in
        # autocommit and no data transaction spans network activity.
        engine = self.sessions.kw["bind"]
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            if not connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK}):
                raise RunAlreadyActive("another ingestion network command is active")
            try:
                yield
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK})

    @staticmethod
    def _source_rows(session: Session, candidates: list[DiscoveredURL]) -> dict[str, UUID]:
        sources = {}
        for offset in range(0, len(candidates), 500):
            batch = candidates[offset:offset + 500]
            rows = [{
                "canonical_url": item.canonical_url,
                "original_url": item.original_url,
                "document_type": DocumentType.PDF if item.canonical_url.split("?", 1)[0].lower().endswith(".pdf") else DocumentType.OTHER,
            } for item in batch]
            session.execute(insert(SourceDocument).values(rows).on_conflict_do_nothing(
                index_elements=[SourceDocument.canonical_url],
            ))
            identities = session.execute(
                select(SourceDocument.canonical_url, SourceDocument.id)
                .where(SourceDocument.canonical_url.in_([item.canonical_url for item in batch]))
            )
            sources.update({url: source_id for url, source_id in identities})
        return sources

    def observe(
        self, method: DiscoveryMethod, origin: str, candidates: list[DiscoveredURL], *,
        complete: bool = False, snapshot: DiscoveryFetch | None = None,
        target: bool = False,
    ) -> tuple[int, int, int, UUID | None]:
        with self.sessions.begin() as session:
            # Serialize repeated observations of a provider resource, including
            # resources that have not yet produced any inventory rows.
            session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {
                "key": f"{method}:{origin}",
            })
            if snapshot is not None:
                newer_snapshot = session.scalar(select(DiscoveryFetch.id).where(
                    DiscoveryFetch.method == method, DiscoveryFetch.requested_url == origin,
                    DiscoveryFetch.fetched_at > snapshot.fetched_at, DiscoveryFetch.complete.is_(True),
                ).limit(1))
                if newer_snapshot:
                    snapshot.complete = False
                    session.add(snapshot)
                    return 0, 0, 0, None
            candidates = sorted(
                {item.canonical_url: item for item in candidates}.values(),
                key=lambda item: item.canonical_url,
            )
            ids = self._source_rows(session, candidates)
            known = {
                record.source_document_id: record for record in session.scalars(
                    select(URLDiscoveryRecord).where(
                        URLDiscoveryRecord.method == method,
                        URLDiscoveryRecord.discovery_source_url == origin,
                    )
                )
            }
            previously_jobbed = set(session.scalars(
                select(CrawlJob.source_document_id).where(CrawlJob.source_document_id.in_(ids.values())).distinct()
            )) if ids and not target else set()
            queued = {
                job.source_document_id: job for job in session.scalars(
                    select(CrawlJob).where(
                        CrawlJob.source_document_id.in_(ids.values()), CrawlJob.status == CrawlStatus.QUEUED,
                    ).order_by(CrawlJob.source_document_id).with_for_update()
                )
            } if ids else {}
            added = removed = modified = 0
            for item in candidates:
                source_id = ids[item.canonical_url]
                prior = known.pop(source_id, None)
                fields = {
                    "parent_url": item.parent_url, "depth": item.depth, "category": item.category,
                    "priority": item.priority, "anchor": item.anchor, "description": item.description,
                    "preferred": item.preferred, "source_last_modified_at": item.last_modified,
                }
                if prior is None:
                    session.add(URLDiscoveryRecord(
                        source_document_id=source_id, method=method, discovery_source_url=origin,
                        first_discovered_at=item.discovered_at, last_discovered_at=item.discovered_at, **fields,
                    ))
                    added += 1
                else:
                    if prior.removed_at is not None:
                        added += 1
                    elif any(getattr(prior, key) != value for key, value in fields.items()):
                        modified += 1
                    prior.removed_at = None
                    prior.last_discovered_at = item.discovered_at
                    for key, value in fields.items():
                        setattr(prior, key, value)
                if source_id in queued:
                    job = queued[source_id]
                    job.priority = max(job.priority, item.priority)
                    job.discovery_depth = min(job.discovery_depth, item.depth)
                elif target or source_id not in previously_jobbed:
                    kind = CrawlJobType.MANUAL_REFRESH if target else CrawlJobType.INITIAL
                    _schedule(session, source_id, kind, item.priority, item.depth)
            if complete:
                for prior in known.values():
                    if prior.removed_at is None:
                        prior.removed_at = snapshot.fetched_at if snapshot is not None else utcnow()
                        removed += 1
            if snapshot is not None:
                snapshot.added, snapshot.removed, snapshot.modified = added, removed, modified
                snapshot.complete = complete
                session.add(snapshot)
            return added, removed, modified, next(iter(ids.values()), None)

    def record_discovery(self, snapshot: DiscoveryFetch) -> None:
        with self.sessions.begin() as session:
            session.add(snapshot)

    def recover(self, limit: int) -> int:
        with self.sessions.begin() as session:
            now = session.scalar(select(func.clock_timestamp()))
            expired = list(session.scalars(select(CrawlJob).where(
                CrawlJob.status == CrawlStatus.RUNNING,
                or_(CrawlJob.lease_expires_at <= now, CrawlJob.lease_expires_at.is_(None)),
            ).order_by(CrawlJob.lease_expires_at).limit(limit).with_for_update(skip_locked=True)))
            for job in expired:
                attempt = self._attempt(session, job)
                if attempt:
                    attempt.completed_at = now
                    attempt.failure = Failure.INTERRUPTED
                job.worker_id = job.lease_expires_at = None
                job.failure_category = Failure.INTERRUPTED
                job.retry_count += 1
                if job.retry_count > self.retries:
                    job.status = CrawlStatus.FAILED
                    job.completed_at = now if job.started_at else None
                else:
                    job.status = CrawlStatus.QUEUED
                    job.scheduled_at = now
            return len(expired)

    def claim(
        self, source_id: UUID | None = None, job_type: CrawlJobType | None = None,
    ) -> Claim | None:
        with self.sessions.begin() as session:
            now = session.scalar(select(func.clock_timestamp()))
            order = CrawlJob.priority + extract("epoch", now - CrawlJob.created_at) / 3600
            query = select(CrawlJob).where(
                CrawlJob.status == CrawlStatus.QUEUED, CrawlJob.scheduled_at <= now,
                CrawlJob.source_document_id.is_not(None),
            )
            paused_host = exists().where(
                or_(
                    CrawlerHostControl.host == _url_host(SourceDocument.canonical_url),
                    CrawlerHostControl.host == _attempted_host(),
                ),
                _access_paused(),
            )
            query = query.join(SourceDocument, SourceDocument.id == CrawlJob.source_document_id).where(
                ~paused_host
            )
            if source_id is not None:
                query = query.where(CrawlJob.source_document_id == source_id)
            if job_type is not None:
                query = query.where(CrawlJob.job_type == job_type)
            job = session.scalar(query.order_by(
                order.desc(), CrawlJob.scheduled_at, CrawlJob.id,
            ).limit(1).with_for_update(of=CrawlJob, skip_locked=True))
            if job is None:
                return None
            source = session.get(SourceDocument, job.source_document_id)
            latest = self._latest(session, source.id)
            validators = Validators()
            if latest and latest.acquisition_method == "live_crawl" and latest.raw_sha256:
                validators = Validators(source.validator_url, source.etag, source.last_modified)
            job.worker_id = uuid4()
            job.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            job.status = CrawlStatus.RUNNING
            job.started_at = now
            job.completed_at = None
            job.attempt_count += 1
            job.failure_message = None
            session.add(CrawlAttempt(
                crawl_job_id=job.id, number=job.attempt_count, started_at=now,
            ))
            return Claim(
                job.id, source.id, job.worker_id, source.canonical_url, source.original_url, job.discovery_depth,
                job.attempt_count, validators,
                latest.storage_uri if latest and latest.raw_sha256 else None,
            )

    @staticmethod
    def _latest(session: Session, source_id: UUID) -> DocumentVersion | None:
        return session.scalar(select(DocumentVersion).where(
            DocumentVersion.source_document_id == source_id,
        ).order_by(DocumentVersion.version_number.desc()).limit(1))

    @staticmethod
    def _attempt(session: Session, job: CrawlJob) -> CrawlAttempt | None:
        return session.scalar(select(CrawlAttempt).where(
            CrawlAttempt.crawl_job_id == job.id, CrawlAttempt.number == job.attempt_count,
        ))

    def complete(
        self, claim: Claim, result: FetchResult, archive: ArchiveResult | None,
        *, canonical_hint: str | None = None,
    ) -> CrawlResult:
        with self.sessions.begin() as session:
            job = session.get(CrawlJob, claim.job_id, with_for_update=True)
            now = session.scalar(select(func.clock_timestamp()))
            if (
                job is None or job.status != CrawlStatus.RUNNING
                or job.worker_id != claim.worker_id or job.lease_expires_at <= now
            ):
                return CrawlResult(claim.job_id, claim.source_id, None, "lease_lost", failure=Failure.INTERRUPTED)
            source = session.get(SourceDocument, claim.source_id, with_for_update=True)
            attempt = self._attempt(session, job)
            job.worker_id = job.lease_expires_at = None
            job.http_status = result.status
            attempt.completed_at = now
            attempt.duration_ms = result.duration_ms
            attempt.http_status = result.status
            attempt.requested_url = result.requested_url
            attempt.normalized_url = result.normalized_url
            attempt.request_method = result.request_method
            attempt.final_url = result.final_url
            attempt.redirected = result.redirected
            attempt.response_headers = result.response_headers
            attempt.content_type = result.content_type
            attempt.response_message = result.response_message
            attempt.retry_after = result.retry_after
            latest = self._latest(session, source.id)
            failure = result.failure
            if failure is None and result.status == 304 and (
                latest is None or latest.acquisition_method != "live_crawl"
                or not latest.raw_sha256 or latest.storage_uri != claim.latest_ref
                or claim.validators != Validators(source.validator_url, source.etag, source.last_modified)
            ):
                failure = Failure.INVALID_304
            if failure is None and result.status != 304 and archive is None:
                failure = Failure.STORAGE

            if failure is not None:
                if result.status is not None or failure not in (Failure.BUDGET, Failure.HTTP_DENIED):
                    source.last_crawled_at = now
                return self._failed(session, job, attempt, source, failure, result, now)

            if result.status == 304:
                version = latest
                change = Change.UNCHANGED
            elif (
                latest is not None and latest.acquisition_method == "live_crawl"
                and latest.raw_sha256 == archive.sha256
            ):
                version = latest
                change = Change.UNCHANGED
            else:
                version = DocumentVersion(
                    source_document_id=source.id,
                    version_number=(latest.version_number + 1) if latest else 1,
                    raw_sha256=archive.sha256, raw_size=archive.size, storage_uri=archive.reference,
                    final_url=result.final_url, canonical_hint=canonical_hint,
                    content_type=result.content_type, http_status=result.status, crawled_at=result.fetched_at,
                    acquisition_method="live_crawl", acquired_at=result.fetched_at,
                    acquisition_source_url=result.requested_url,
                )
                session.add(version)
                session.flush()
                change = Change.CHANGED if latest else Change.NEW
            if archive is not None:
                source.document_type = DocumentType.PDF if archive.kind == ContentKind.PDF else DocumentType.HTML
                attempt.archive_size = archive.size
                attempt.archive_reused = archive.existed
            attempt.archive_ref = version.storage_uri
            attempt.version_id = version.id
            attempt.change = change
            if result.status == 304:
                source.etag = result.validators.etag or source.etag
                source.last_modified = result.validators.last_modified or source.last_modified
            else:
                source.etag, source.last_modified = result.validators.etag, result.validators.last_modified
            source.validator_url = result.final_url
            source.last_crawled_at = source.last_successful_crawl_at = now
            source.status = SourceStatus.AVAILABLE
            job.status, job.completed_at, job.failure_category = CrawlStatus.SUCCEEDED, now, None
            job.failure_message = None
            return CrawlResult(
                job.id, source.id, version.id, job.status, change, archive=version.storage_uri,
                archived_kind=archive.kind if archive else None,
                archived_bytes=archive.size if archive else 0,
                archive_reused=bool(archive and archive.existed),
            )

    def _failed(self, session, job, attempt, source, failure, result, now) -> CrawlResult:
        transient = failure in TRANSIENT
        deferred = failure == Failure.BUDGET or (
            failure in (Failure.HTTP_RETRY, Failure.HTTP_DENIED) and result.status is None
        )
        attempt.failure = job.failure_category = failure
        message = result.response_message
        if failure == Failure.HTTP_DENIED and result.status in (401, 403):
            message = (
                "HTTP access denied; this host is paused pending administrator confirmation."
                + (f" Remote response: {message}" if message else "")
            )
            self._pause_access_host(session, result.final_url, message, now)
        elif message is None:
            message = failure.value.replace("_", " ")
        attempt.failure_message = job.failure_message = message
        attempt.change = None if deferred else Change.TEMPORARY if transient else Change.REVIEW
        if not deferred and failure in (Failure.HTTP_DENIED, Failure.HTTP_MISSING):
            source.status = SourceStatus.UNAVAILABLE
        if transient and not deferred:
            job.retry_count += 1
        if deferred or (transient and job.retry_count <= self.retries):
            backoff = 0 if failure in (Failure.BUDGET, Failure.HTTP_DENIED) else min(300, 2 ** job.retry_count) + uniform(0, 1)
            job.scheduled_at = max(now + timedelta(seconds=backoff), result.retry_after or now)
            job.status = CrawlStatus.QUEUED
        else:
            job.status = CrawlStatus.SKIPPED if failure in SKIPPED else CrawlStatus.FAILED
            job.completed_at = now
        return CrawlResult(job.id, source.id, None, job.status, attempt.change, failure=failure)

    def _pause_access_host(
        self, session: Session, source_url: str, message: str, now: datetime,
    ) -> None:
        host = urlsplit(source_url).hostname
        if host is None:
            return
        statement = insert(CrawlerHostControl).values(
            host=host, denial_count=1, paused_at=now, last_denied_at=now,
            failure_message=message,
        ).on_conflict_do_update(
            index_elements=[CrawlerHostControl.host],
            set_={
                "denial_count": CrawlerHostControl.denial_count + 1,
                "paused_at": now,
                "last_denied_at": now,
                "failure_message": message,
                "updated_at": now,
            },
        )
        session.execute(statement)

    def schedule_refresh(self, limit: int, hours: float, *, dry_run: bool = False) -> int:
        cutoff = utcnow() - timedelta(hours=hours)
        fresh = func.coalesce(SourceDocument.last_crawled_at, SourceDocument.created_at)
        active = exists().where(CrawlJob.source_document_id == SourceDocument.id, CrawlJob.status.in_(ACTIVE))
        return self._schedule_batch(
            select(SourceDocument.id).where(
                fresh <= cutoff, SourceDocument.status != SourceStatus.UNAVAILABLE, ~active,
            ).order_by(fresh, SourceDocument.id),
            CrawlJobType.SCHEDULED_REFRESH, limit, dry_run,
        )

    def schedule_failed(self, limit: int, *, dry_run: bool = False) -> int:
        latest = select(
            CrawlJob.source_document_id, CrawlJob.status, CrawlJob.failure_category,
            func.row_number().over(
                partition_by=CrawlJob.source_document_id,
                order_by=(CrawlJob.created_at.desc(), CrawlJob.id.desc()),
            ).label("rank"),
        ).where(CrawlJob.source_document_id.is_not(None)).subquery()
        return self._schedule_batch(
            select(latest.c.source_document_id).where(
                latest.c.rank == 1, latest.c.status == CrawlStatus.FAILED,
                latest.c.failure_category.in_(TRANSIENT | {Failure.INTERRUPTED}),
            ).order_by(latest.c.source_document_id),
            CrawlJobType.RETRY, limit, dry_run,
        )

    def _schedule_batch(self, query, kind: CrawlJobType, limit: int, dry_run: bool) -> int:
        with self.sessions.begin() as session:
            sources = list(session.scalars(query.limit(limit)))
            if dry_run:
                return len(sources)
            scheduled = 0
            for source_id in sources:
                best = session.execute(select(
                    func.max(URLDiscoveryRecord.priority), func.min(URLDiscoveryRecord.depth),
                ).where(URLDiscoveryRecord.source_document_id == source_id)).one()
                scheduled += _schedule(session, source_id, kind, best[0] or 50, best[1] or 0)
            return scheduled

    def host_pauses(self) -> list[tuple[str, datetime]]:
        with self.sessions() as session:
            combined = select(CrawlAttempt.final_url, CrawlAttempt.retry_after).where(
                CrawlAttempt.retry_after > func.now()
            ).union_all(select(DiscoveryFetch.final_url, DiscoveryFetch.retry_after).where(
                DiscoveryFetch.retry_after > func.now()
            ))
            return [tuple(row) for row in session.execute(combined)]

    def paused_access_hosts(self) -> list[str]:
        with self.sessions() as session:
            return list(session.scalars(select(CrawlerHostControl.host).where(
                _access_paused(),
            ).order_by(CrawlerHostControl.host)))

    def paused_queued_access_jobs(
        self, source_id: UUID | None = None, job_type: CrawlJobType | None = None,
    ) -> dict[str, int]:
        host = CrawlerHostControl.host
        query = select(host, func.count(CrawlJob.id)).select_from(CrawlJob).join(
            SourceDocument, SourceDocument.id == CrawlJob.source_document_id,
        ).join(
            CrawlerHostControl,
            or_(host == _url_host(SourceDocument.canonical_url), host == _attempted_host()),
        ).where(
            CrawlJob.status == CrawlStatus.QUEUED,
            CrawlJob.scheduled_at <= func.clock_timestamp(),
            _access_paused(),
        )
        if source_id is not None:
            query = query.where(CrawlJob.source_document_id == source_id)
        if job_type is not None:
            query = query.where(CrawlJob.job_type == job_type)
        with self.sessions() as session:
            return {
                host_name: count
                for host_name, count in session.execute(query.group_by(host).order_by(host))
            }

    def resume_access(self, host: str, *, authorized: bool) -> int:
        if not authorized:
            raise ValueError("administrator confirmation of authorized access is required")
        with self.sessions.begin() as session:
            control = session.get(CrawlerHostControl, host, with_for_update=True)
            if control is None or not control.is_paused:
                raise ValueError(f"crawler host {host} is not paused")
            now = session.scalar(select(func.clock_timestamp()))
            control.resumed_at = now

            newer = aliased(CrawlJob)
            denied = session.execute(
                select(CrawlJob, SourceDocument)
                .join(SourceDocument, SourceDocument.id == CrawlJob.source_document_id)
                .where(
                    CrawlJob.status == CrawlStatus.FAILED,
                    CrawlJob.failure_category == Failure.HTTP_DENIED,
                    CrawlJob.http_status.in_((401, 403)),
                    func.coalesce(_attempted_host(), _url_host(SourceDocument.canonical_url)) == host,
                    ~exists().where(
                        newer.source_document_id == CrawlJob.source_document_id,
                        or_(
                            newer.created_at > CrawlJob.created_at,
                            and_(newer.created_at == CrawlJob.created_at, newer.id > CrawlJob.id),
                        ),
                    ),
                )
                .order_by(CrawlJob.created_at, CrawlJob.id)
            ).all()
            requeued = 0
            for failed_job, source in denied:
                if _schedule(
                    session, source.id, CrawlJobType.RETRY, failed_job.priority, failed_job.discovery_depth,
                ):
                    if source.status == SourceStatus.UNAVAILABLE:
                        source.status = SourceStatus.DISCOVERED
                    requeued += 1
            return requeued

    def import_authorized_file(
        self, *, canonical_url: str, original_url: str, content_type: str,
        kind: ContentKind, sha256: str, size: int, storage_uri: str, acquired_at: datetime,
    ) -> tuple[UUID, UUID, int, datetime]:
        document_type = DocumentType.PDF if kind == ContentKind.PDF else DocumentType.HTML
        with self.sessions.begin() as session:
            session.execute(insert(SourceDocument).values(
                canonical_url=canonical_url, original_url=original_url, document_type=document_type,
            ).on_conflict_do_nothing(index_elements=[SourceDocument.canonical_url]))
            source = session.execute(
                select(SourceDocument).where(SourceDocument.canonical_url == canonical_url).with_for_update()
            ).scalar_one()
            latest = self._latest(session, source.id)
            if latest and latest.acquisition_method == "authorized_file_import" and latest.raw_sha256 == sha256:
                return source.id, latest.id, latest.version_number, latest.acquired_at
            version_number = latest.version_number + 1 if latest else 1
            source.validator_url = source.etag = source.last_modified = None
            source.document_type = document_type
            version = DocumentVersion(
                source_document_id=source.id,
                version_number=version_number,
                raw_sha256=sha256,
                raw_size=size,
                storage_uri=storage_uri,
                final_url=canonical_url,
                content_type=content_type,
                crawled_at=None,
                acquisition_method="authorized_file_import",
                acquired_at=acquired_at,
                acquisition_source_url=original_url,
            )
            session.add(version)
            session.flush()
            return source.id, version.id, version.version_number, acquired_at

    @staticmethod
    def _redacted_url(value: str | None) -> str | None:
        if not value:
            return None
        parts = urlsplit(value)
        return f"{parts.scheme}://{parts.hostname}{parts.path}"

    def readiness_report(self) -> dict:
        with self.sessions() as session:
            job_counts = {
                str(status): count
                for status, count in session.execute(
                    select(CrawlJob.status, func.count()).group_by(CrawlJob.status)
                )
            }
            discovered_by_method = {
                str(method): count
                for method, count in session.execute(
                    select(
                        URLDiscoveryRecord.method,
                        func.count(func.distinct(URLDiscoveryRecord.source_document_id)),
                    ).group_by(URLDiscoveryRecord.method)
                )
            }
            discovery_counts: dict[tuple[str, str], int] = {}
            for source_url, method, count in session.execute(
                select(
                    URLDiscoveryRecord.discovery_source_url,
                    URLDiscoveryRecord.method,
                    func.count(func.distinct(URLDiscoveryRecord.source_document_id)),
                ).group_by(URLDiscoveryRecord.discovery_source_url, URLDiscoveryRecord.method)
            ):
                discovery_counts[
                    (str(method), self._redacted_url(source_url) or source_url)
                ] = count
            ranked_fetches = select(
                DiscoveryFetch,
                func.row_number().over(
                    partition_by=(DiscoveryFetch.method, DiscoveryFetch.requested_url),
                    order_by=(DiscoveryFetch.fetched_at.desc(), DiscoveryFetch.id.desc()),
                ).label("rank"),
            ).subquery()
            latest_fetch = aliased(DiscoveryFetch, ranked_fetches)
            fetches = list(session.scalars(select(latest_fetch).where(ranked_fetches.c.rank == 1)))
            latest_sources = {(str(fetch.method), fetch.requested_url): fetch for fetch in fetches}
            source_results = [
                {
                    "method": method,
                    "url": self._redacted_url(fetch.requested_url),
                    "status": fetch.http_status,
                    "failure": str(fetch.failure) if fetch.failure else None,
                    "content_type": fetch.content_type,
                    "parsed": fetch.failure is None and method == DiscoveryMethod.SITEMAP.value,
                    "unique_urls_discovered": discovery_counts.get((
                        method, self._redacted_url(fetch.requested_url) or "",
                    ), 0),
                    "fetched_at": fetch.fetched_at.isoformat(),
                }
                for (method, _), fetch in sorted(latest_sources.items())
            ]
            total_discovered = session.scalar(select(func.count()).select_from(SourceDocument)) or 0
            successful_fetches = session.scalar(select(func.count()).select_from(CrawlAttempt).where(
                CrawlAttempt.completed_at.is_not(None),
                CrawlAttempt.failure.is_(None),
            )) or 0
            access_denied_count = session.scalar(select(func.count()).select_from(CrawlAttempt).where(
                CrawlAttempt.http_status.in_((401, 403)),
                CrawlAttempt.failure == Failure.HTTP_DENIED,
            )) or 0
            other_failures = {
                str(failure): count
                for failure, count in session.execute(
                    select(CrawlAttempt.failure, func.count())
                    .where(
                        CrawlAttempt.failure.is_not(None),
                        CrawlAttempt.failure != Failure.HTTP_DENIED,
                    )
                    .group_by(CrawlAttempt.failure)
                )
            }
            archived_documents = session.scalar(select(
                func.count(func.distinct(DocumentVersion.source_document_id))
            ).where(DocumentVersion.raw_sha256.is_not(None))) or 0
            version_count = session.scalar(select(func.count()).select_from(DocumentVersion)) or 0
            denied_rows = session.execute(
                select(CrawlAttempt, SourceDocument.canonical_url, SourceDocument.original_url)
                .join(CrawlJob, CrawlJob.id == CrawlAttempt.crawl_job_id)
                .join(SourceDocument, SourceDocument.id == CrawlJob.source_document_id)
                .where(CrawlAttempt.failure == Failure.HTTP_DENIED, CrawlAttempt.http_status.in_((401, 403)))
                .order_by(CrawlAttempt.started_at.desc())
                .limit(20)
            ).all()
            denied_host = _url_host(func.coalesce(CrawlAttempt.final_url, SourceDocument.canonical_url))
            affected_hosts = {
                host: count for host, count in session.execute(
                    select(denied_host, func.count())
                    .select_from(CrawlAttempt)
                    .join(CrawlJob, CrawlJob.id == CrawlAttempt.crawl_job_id)
                    .join(SourceDocument, SourceDocument.id == CrawlJob.source_document_id)
                    .where(CrawlAttempt.failure == Failure.HTTP_DENIED, CrawlAttempt.http_status.in_((401, 403)))
                    .group_by(denied_host)
                ) if host
            }
            diagnostics = []
            observed_headers: set[str] = set()
            for attempt, canonical_url, original_url in denied_rows:
                observed_headers.update(attempt.response_headers.keys())
                diagnostics.append({
                    "requested_url": self._redacted_url(attempt.requested_url or original_url),
                    "normalized_url": self._redacted_url(attempt.normalized_url or canonical_url),
                    "final_url": self._redacted_url(attempt.final_url),
                    "method": attempt.request_method,
                    "status": attempt.http_status,
                    "requested_at": attempt.started_at.isoformat(),
                    "redirected": attempt.redirected,
                    "content_type": attempt.content_type,
                    "response_headers": attempt.response_headers,
                    "message": attempt.response_message,
                })
            controls = list(session.scalars(
                select(CrawlerHostControl).order_by(CrawlerHostControl.host)
            ))
            paused_hosts = [control.host for control in controls if control.is_paused]
            failures = sum(fetch.failure is not None for fetch in latest_sources.values())
            successful_discovery = sum(fetch.failure is None for fetch in latest_sources.values())
            discovery_status = (
                "not_run" if not fetches
                else "failed" if not successful_discovery
                else "partial" if failures
                else "complete"
            )
            evidence = [
                f"{access_denied_count} persisted document attempts were classified as access denied.",
                f"{len(affected_hosts)} host(s) returned document access denials.",
                "No document versions were created from denied response bodies.",
            ]
            if observed_headers:
                evidence.append(f"Sanitized response headers recorded: {sorted(observed_headers)}.")
            else:
                evidence.append("The historical attempts contain no response headers or body excerpt.")
            suspected = {
                "assessment": (
                    "External HTTP access restriction is evident; the responding component "
                    "(origin, CDN, WAF, proxy, or other intermediary) is undetermined."
                    if access_denied_count else "No persisted document access denials."
                ),
                "evidence": evidence,
                "uncertainty": (
                    "HTTP 403 and an unchanged final URL do not identify which network component "
                    "generated the response."
                ),
            }
            return {
                "discovery_status": discovery_status,
                "discovered_url_count": total_discovered,
                "discovered_by_method": discovered_by_method,
                "discovered_by_source": {
                    f"{method}|{url}": count
                    for (method, url), count in discovery_counts.items()
                },
                "discovery_sources": source_results,
                "pending_jobs": job_counts.get(CrawlStatus.QUEUED.value, 0),
                "running_jobs": job_counts.get(CrawlStatus.RUNNING.value, 0),
                "successful_fetch_count": successful_fetches,
                "access_denied_count": access_denied_count,
                "other_failure_categories": other_failures,
                "archived_document_count": archived_documents,
                "version_count": version_count,
                "affected_hosts": [
                    {"host": host, "access_denied_count": count}
                    for host, count in sorted(affected_hosts.items())
                ],
                "paused_hosts": paused_hosts,
                "suspected_cause": suspected,
                "organizer_blockers": [
                    "Confirm the approved crawler user-agent, source scope, request rate, and access method.",
                    "Ask the site operator to review the recorded timestamps, paths, status codes, and request identifiers.",
                    "Request an approved export or snapshot if direct document access is not available.",
                ] if access_denied_count else [],
                "recent_denials": diagnostics,
            }

    def status(self) -> dict:
        with self.sessions() as session:
            grouped = lambda model, field: {str(key): total for key, total in session.execute(
                select(field, func.count()).select_from(model).group_by(field)
            ) if key is not None}
            versions = session.execute(select(
                func.count(), func.count(DocumentVersion.raw_sha256),
                func.count(DocumentVersion.extracted_text),
                func.count().filter(DocumentVersion.processing_status == "ready"),
            )).one()
            storage = select(CrawlAttempt.archive_ref.label("ref"), CrawlAttempt.archive_size.label("size")).where(
                CrawlAttempt.archive_size.is_not(None)
            ).union(select(DiscoveryFetch.storage_uri, DiscoveryFetch.size).where(DiscoveryFetch.storage_uri.is_not(None))).subquery()
            counts = session.execute(select(
                func.count().filter(CrawlAttempt.archive_reused.is_(True)),
                func.round(func.avg(CrawlAttempt.duration_ms)),
                func.count().filter(CrawlAttempt.completed_at.is_not(None)),
            )).one()
            return {
                "unique_approved_urls": session.scalar(select(func.count()).select_from(SourceDocument)),
                "discovery_observations": grouped(URLDiscoveryRecord, URLDiscoveryRecord.method),
                "discovery_source_failures": grouped(DiscoveryFetch, DiscoveryFetch.failure),
                "documents": grouped(SourceDocument, SourceDocument.document_type),
                "availability": grouped(SourceDocument, SourceDocument.status),
                "jobs": grouped(CrawlJob, CrawlJob.status),
                "failure_reasons": grouped(CrawlAttempt, CrawlAttempt.failure),
                "change_outcomes": grouped(CrawlAttempt, CrawlAttempt.change),
                "versions": dict(zip(("total", "raw_archived", "extracted", "indexed"), versions)),
                "archived_bytes_unique": int(session.scalar(select(func.coalesce(func.sum(storage.c.size), 0)))),
                "deduplicated_page_downloads": counts[0],
                "average_attempt_ms": int(counts[1]) if counts[1] is not None else None,
                "completed_attempts": counts[2],
                "retry_count": session.scalar(select(func.coalesce(func.sum(CrawlJob.retry_count), 0))),
                "oldest_pending_refresh": session.scalar(select(func.min(CrawlJob.scheduled_at)).where(
                    CrawlJob.status == CrawlStatus.QUEUED,
                    CrawlJob.job_type.in_((CrawlJobType.SCHEDULED_REFRESH, CrawlJobType.MANUAL_REFRESH)),
                )),
                "last_successful_refresh": session.scalar(select(func.max(CrawlJob.completed_at)).where(
                    CrawlJob.status == CrawlStatus.SUCCEEDED,
                    CrawlJob.job_type.in_((CrawlJobType.SCHEDULED_REFRESH, CrawlJobType.MANUAL_REFRESH)),
                )),
            }

    def inventory(self, limit: int, offset: int) -> list[dict]:
        with self.sessions() as session:
            rows = session.execute(select(
                SourceDocument.canonical_url, SourceDocument.status, SourceDocument.document_type,
                func.array_agg(func.distinct(cast(URLDiscoveryRecord.method, String))).filter(URLDiscoveryRecord.id.is_not(None)),
                func.max(URLDiscoveryRecord.priority),
            ).outerjoin(
                URLDiscoveryRecord, and_(
                    URLDiscoveryRecord.source_document_id == SourceDocument.id,
                    URLDiscoveryRecord.removed_at.is_(None),
                ),
            ).group_by(SourceDocument.id).order_by(
                func.max(URLDiscoveryRecord.priority).desc().nulls_last(), SourceDocument.canonical_url,
            ).limit(limit).offset(offset))
            return [{
                "url": row[0], "status": row[1], "type": row[2], "methods": row[3] or [], "priority": row[4],
            } for row in rows]


    def job_inventory(self, limit: int, offset: int, status: CrawlStatus | None = None) -> list[dict]:
        query = select(
            CrawlJob.id.label("id"), SourceDocument.canonical_url.label("url"),
            CrawlJob.status, CrawlJob.job_type, CrawlJob.priority, CrawlJob.attempt_count,
            CrawlJob.retry_count, CrawlJob.scheduled_at, CrawlJob.lease_expires_at,
            CrawlJob.completed_at, CrawlJob.http_status, CrawlJob.failure_category,
        ).outerjoin(SourceDocument, SourceDocument.id == CrawlJob.source_document_id)
        if status is not None:
            query = query.where(CrawlJob.status == status)
        with self.sessions() as session:
            rows = session.execute(query.order_by(
                CrawlJob.created_at.desc(), CrawlJob.id.desc(),
            ).limit(limit).offset(offset))
            return [dict(row) for row in rows.mappings()]
