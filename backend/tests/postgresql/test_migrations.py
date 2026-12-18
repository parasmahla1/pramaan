from datetime import datetime, timezone
from uuid import uuid4

from alembic import command
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker

from app.ingestion.repository import Repository
from app.models import Base


def test_clean_upgrade_previous_revision_and_downgrade(temporary_database, migration_config):
    with temporary_database() as engine, engine.connect() as connection:
        config = migration_config(connection)

        def check_state(revision, *, extension, domain_tables):
            assert MigrationContext.configure(connection).get_current_revision() == revision
            has_vector = connection.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"))
            assert has_vector == extension
            names = set(inspect(connection).get_table_names()) - {"alembic_version"}
            assert names == domain_tables
            connection.rollback()

        domain_tables = set(Base.metadata.tables)
        check_state(None, extension=False, domain_tables=set())
        command.upgrade(config, "head")
        check_state("0005_crawler_access_diagnostics", extension=True, domain_tables=domain_tables)
        command.check(config)
        connection.rollback()

        command.downgrade(config, "0001_enable_vector")
        check_state("0001_enable_vector", extension=True, domain_tables=set())
        command.upgrade(config, "head")
        check_state("0005_crawler_access_diagnostics", extension=True, domain_tables=domain_tables)
        command.downgrade(config, "base")
        check_state(None, extension=True, domain_tables=set())

        command.upgrade(config, "head")
        check_state("0005_crawler_access_diagnostics", extension=True, domain_tables=domain_tables)
        command.check(config)


def test_existing_access_denials_pause_host_without_changing_queue(
    temporary_database, migration_config,
):
    with temporary_database() as engine, engine.connect() as connection:
        config = migration_config(connection)
        command.upgrade(config, "0004_ingestion")
        denied_id, queued_id = uuid4(), uuid4()
        denied_job_id, queued_job_id = uuid4(), uuid4()
        now = datetime.now(timezone.utc)
        connection.execute(text("""
            INSERT INTO source_documents (id, canonical_url, original_url, document_type)
            VALUES
                (:denied_id, 'https://fixture.example/denied', 'https://fixture.example/denied', 'other'),
                (:queued_id, 'https://fixture.example/pending', 'https://fixture.example/pending', 'other')
        """), {"denied_id": denied_id, "queued_id": queued_id})
        connection.execute(text("""
            INSERT INTO crawl_jobs (
                id, source_document_id, job_type, status, started_at, completed_at,
                attempt_count, http_status, failure_category
            )
            VALUES
                (:denied_job, :denied_source, 'initial', 'failed', :now, :now, 1, 403, 'access_denied'),
                (:queued_job, :queued_source, 'initial', 'queued', NULL, NULL, 0, NULL, NULL)
        """), {
            "denied_job": denied_job_id, "denied_source": denied_id,
            "queued_job": queued_job_id, "queued_source": queued_id, "now": now,
        })
        connection.execute(text("""
            INSERT INTO crawl_attempts (
                id, crawl_job_id, number, started_at, completed_at, http_status,
                failure, final_url
            )
            VALUES (
                :attempt_id, :job_id, 1, :now, :now, 403, 'access_denied',
                'https://fixture.example/denied'
            )
        """), {"attempt_id": uuid4(), "job_id": denied_job_id, "now": now})
        version_id = uuid4()
        connection.execute(text("""
            INSERT INTO document_versions (
                id, source_document_id, version_number, content_hash, extracted_text,
                extractor_version, crawled_at
            ) VALUES (:version, :source, 1, 'digest', 'legacy payload', 'fixture', :now)
        """), {"version": version_id, "source": queued_id, "now": now})
        connection.commit()

        command.upgrade(config, "head")
        version = connection.execute(text("""
            SELECT acquired_at, acquisition_source_url, extracted_text
            FROM document_versions WHERE id = :version
        """), {"version": version_id}).one()
        assert version == (now, "https://fixture.example/pending", "legacy payload")
        assert MigrationContext.configure(connection).get_current_revision() == (
            "0005_crawler_access_diagnostics"
        )
        assert connection.scalar(text(
            "SELECT count(*) FROM crawl_jobs WHERE status = 'queued'"
        )) == 1
        assert connection.scalar(text(
            "SELECT denial_count FROM crawler_host_controls WHERE host = 'fixture.example'"
        )) == 1
        connection.commit()

        repository = Repository(
            sessionmaker(bind=engine, expire_on_commit=False),
            retries=2,
            lease_seconds=60,
        )
        assert repository.paused_access_hosts() == ["fixture.example"]
        assert repository.claim() is None
