"""Operator interface for discovery and bounded crawler batches."""
import argparse
import asyncio
import json
import logging
import signal
import sys

from pydantic import ValidationError
from pydantic_settings import SettingsError
from sqlalchemy.exc import SQLAlchemyError

from app.ingestion.config import CrawlerSettings
from app.ingestion.fetcher import Fetcher
from app.ingestion.policy import URLRejected
from app.ingestion.repository import Repository, RunAlreadyActive
from app.ingestion.service import Ingestion
from app.ingestion.storage import LocalRawStorage
from app.models.enums import CrawlJobType, CrawlStatus


def positive(value: str) -> int:
    parsed = int(value)
    if not 1 <= parsed <= 500:
        raise argparse.ArgumentTypeError("expected a limit between 1 and 500")
    return parsed


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Discover, archive and refresh approved public documents.")
    commands = root.add_subparsers(dest="command", required=True)
    discover = commands.add_parser("discover", help="register candidates without fetching document pages")
    discover.add_argument("--source", choices=("all", "seed", "llms_txt", "sitemap"))
    discover.add_argument("--seed", action="append")
    crawl = commands.add_parser("crawl", help="process a bounded batch of queued jobs")
    crawl.add_argument("--limit", type=positive)
    crawl.add_argument("--url", help="schedule and process one approved document")
    resume = commands.add_parser("resume", help="recover expired leases and process queued jobs")
    resume.add_argument("--limit", type=positive)
    refresh = commands.add_parser("refresh", help="schedule and process due refreshes")
    refresh.add_argument("--due", action="store_true", required=True)
    refresh.add_argument("--limit", type=positive, default=20)
    retry = commands.add_parser("retry-failed", help="queue a new attempt for recently failed sources")
    retry.add_argument("--limit", type=positive, default=10)
    status = commands.add_parser("status", help="show cumulative inventory and queue metrics")
    status.add_argument("--inventory", action="store_true", help="list canonical inventory with provenance and priority")
    status.add_argument("--jobs", action="store_true", help="list individual crawl jobs")
    status.add_argument("--job-status", type=CrawlStatus, choices=list(CrawlStatus))
    status.add_argument("--limit", type=positive, default=20)
    status.add_argument("--offset", type=int, default=0)
    for command in (discover, crawl, resume, refresh, retry):
        command.add_argument("--dry-run", action="store_true")
    return root


async def run(args: argparse.Namespace, settings: CrawlerSettings, repository: Repository) -> dict:
    command = args.command
    limit = getattr(args, "limit", None) or settings.max_pages
    if command == "status":
        return {
            **repository.status(),
            **({"inventory": repository.inventory(limit, args.offset)} if args.inventory else {}),
            **({"job_records": repository.job_inventory(limit, args.offset, args.job_status)}
               if args.jobs or args.job_status is not None else {}),
        }
    if command == "retry-failed":
        return {"scheduled" if not args.dry_run else "eligible": repository.schedule_failed(limit, dry_run=args.dry_run)}
    if command == "discover":
        source = args.source or ("seed" if args.seed else "all")
        if args.dry_run:
            return {
                "source": source, "seeds": [settings.policy().url(url) for url in args.seed or settings.seed_urls],
                "llms_txt": settings.llms_txt_url if settings.llms_txt_enabled and source in ("all", "llms_txt") else None,
                "sitemaps": settings.sitemap_urls if settings.sitemap_enabled and source in ("all", "sitemap") else [],
            }
    else:
        url = getattr(args, "url", None)
        if url:
            url = settings.policy().url(url)
        if limit > settings.max_pages:
            raise ValueError("limit exceeds CRAWLER_MAX_PAGES")
        if args.dry_run:
            report = {"page_request_limit": limit, "url": url, "queue": repository.status()["jobs"]}
            if command == "refresh":
                report["due"] = repository.schedule_refresh(limit, settings.refresh_interval_hours, dry_run=True)
            return report
    with repository.network_run():
        async with Fetcher(settings, limit) as fetcher:
            ingestion = Ingestion(settings, repository, LocalRawStorage(settings.storage_path), fetcher)
            await ingestion.load_host_pauses()
            if command == "discover":
                return await ingestion.discover(source, args.seed)
            if command == "refresh":
                scheduled = repository.schedule_refresh(limit, settings.refresh_interval_hours)
                return {"scheduled": scheduled, **await ingestion.crawl(limit, job_type=CrawlJobType.SCHEDULED_REFRESH)}
            return await ingestion.crawl(limit, url)


async def _run_until_shutdown(
    args: argparse.Namespace, settings: CrawlerSettings, repository: Repository,
) -> dict:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    try:
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    except (NotImplementedError, RuntimeError):
        return await run(args, settings, repository)
    try:
        return await run(args, settings, repository)
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def main(argv: list[str] | None = None) -> int:
    arguments = parser()
    args = arguments.parse_args(argv)
    if getattr(args, "offset", 0) < 0:
        arguments.error("offset must be nonnegative")
    # HTTPX's default logging includes complete URLs and cache validators.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    try:
        settings = CrawlerSettings()
        from app.db.session import SessionLocal

        repository = Repository(SessionLocal, retries=settings.max_retries, lease_seconds=settings.lease_seconds)
        result = asyncio.run(_run_until_shutdown(args, settings, repository))
        print(json.dumps(result, indent=2, sort_keys=True, default=str))
        if result.get("sources") and all(entry["failure"] for entry in result["sources"].values()):
            return 1
        if result.get("outcomes") and not result["outcomes"].get("succeeded") and result.get("failure_reasons"):
            return 1
        return 0
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("Interrupted. Expired frontier leases are recovered by resume.", file=sys.stderr)
        return 130
    except (ValidationError, URLRejected, ValueError, RunAlreadyActive) as error:
        arguments.error(str(error))
    except SettingsError:
        arguments.error("crawler environment contains an invalid setting")
    except ExceptionGroup:
        arguments.exit(1, "A crawl worker failed. Check database connectivity and the archive directory.\n")
    except SQLAlchemyError:
        arguments.exit(1, "Ingestion database operation failed. Check connectivity and Alembic revision.\n")
    except OSError:
        arguments.exit(1, "Ingestion encountered a local I/O error. Check archive permissions.\n")
    return 1
