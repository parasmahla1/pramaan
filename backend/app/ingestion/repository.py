"""Short PostgreSQL transactions for inventory, writer fencing, and versioning."""
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from random import uniform
from uuid import UUID, uuid4

from sqlalchemy import String, and_, cast, exists, extract, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.ingestion.contracts import (
    ArchiveResult, Change, ContentKind, CrawlResult, DiscoveredURL, DiscoveryMethod,
    Failure, FetchResult, Validators, utcnow,
)
from app.models import CrawlAttempt, CrawlJob, DiscoveryFetch, DocumentVersion, SourceDocument, URLDiscoveryRecord
from app.models.enums import CrawlJobType, CrawlStatus, DocumentType, SourceStatus

ACTIVE = (CrawlStatus.QUEUED, CrawlStatus.RUNNING)
ACTIVE_INDEX = text("status IN ('queued', 'running') AND source_document_id IS NOT NULL")
TRANSIENT = {Failure.TIMEOUT, Failure.NETWORK, Failure.HTTP_RETRY, Failure.ROBOTS_UNAVAILABLE, Failure.STORAGE}
SKIPPED = {Failure.BLOCKED, Failure.ROBOTS_DENIED, Failure.DESTINATION, Failure.UNSUPPORTED, Failure.SIZE}
RUN_LOCK = 21863039473358404


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    source_id: UUID
    worker_id: UUID
    url: str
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
            if source_id is not None:
                query = query.where(CrawlJob.source_document_id == source_id)
            if job_type is not None:
                query = query.where(CrawlJob.job_type == job_type)
            job = session.scalar(query.order_by(
                order.desc(), CrawlJob.scheduled_at, CrawlJob.id,
            ).limit(1).with_for_update(skip_locked=True))
            if job is None:
                return None
            source = session.get(SourceDocument, job.source_document_id)
            latest = self._latest(session, source.id)
            job.worker_id = uuid4()
            job.lease_expires_at = now + timedelta(seconds=self.lease_seconds)
            job.status = CrawlStatus.RUNNING
            job.started_at = now
            job.completed_at = None
            job.attempt_count += 1
            session.add(CrawlAttempt(
                crawl_job_id=job.id, number=job.attempt_count, started_at=now,
            ))
            return Claim(
                job.id, source.id, job.worker_id, source.canonical_url, job.discovery_depth,
                job.attempt_count, Validators(source.validator_url, source.etag, source.last_modified),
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
            attempt.final_url = result.final_url
            attempt.retry_after = result.retry_after
            latest = self._latest(session, source.id)
            failure = result.failure
            if failure is None and result.status == 304 and (latest is None or not latest.raw_sha256):
                failure = Failure.INVALID_304
            if failure is None and result.status != 304 and archive is None:
                failure = Failure.STORAGE

            if failure is not None:
                if failure != Failure.BUDGET:
                    source.last_crawled_at = now
                return self._failed(job, attempt, source, failure, result, now)

            if result.status == 304:
                version = latest
                change = Change.UNCHANGED
            elif latest is not None and latest.raw_sha256 == archive.sha256:
                version = latest
                change = Change.UNCHANGED
            else:
                version = DocumentVersion(
                    source_document_id=source.id,
                    version_number=(latest.version_number + 1) if latest else 1,
                    raw_sha256=archive.sha256, raw_size=archive.size, storage_uri=archive.reference,
                    final_url=result.final_url, canonical_hint=canonical_hint,
                    content_type=result.content_type, http_status=result.status, crawled_at=result.fetched_at,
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
            return CrawlResult(
                job.id, source.id, version.id, job.status, change, archive=version.storage_uri,
                archived_kind=archive.kind if archive else None,
                archived_bytes=archive.size if archive else 0,
                archive_reused=bool(archive and archive.existed),
            )

    def _failed(self, job, attempt, source, failure, result, now) -> CrawlResult:
        transient = failure in TRANSIENT
        deferred = failure == Failure.BUDGET or (
            failure == Failure.HTTP_RETRY and result.status is None
        )
        attempt.failure = job.failure_category = failure
        attempt.change = None if deferred else Change.TEMPORARY if transient else Change.REVIEW
        if failure in (Failure.HTTP_DENIED, Failure.HTTP_MISSING):
            source.status = SourceStatus.UNAVAILABLE
        if transient and not deferred:
            job.retry_count += 1
        if deferred or (transient and job.retry_count <= self.retries):
            backoff = 0 if failure == Failure.BUDGET else min(300, 2 ** job.retry_count) + uniform(0, 1)
            job.scheduled_at = max(now + timedelta(seconds=backoff), result.retry_after or now)
            job.status = CrawlStatus.QUEUED
        else:
            job.status = CrawlStatus.SKIPPED if failure in SKIPPED else CrawlStatus.FAILED
            job.completed_at = now
        return CrawlResult(job.id, source.id, None, job.status, attempt.change, failure=failure)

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
