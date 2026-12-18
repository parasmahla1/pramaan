import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.models import DocumentChunk, DocumentVersion, Fact, FactVersion, SourceDocument
from app.models.enums import DocumentType, FactType, ValueType


@pytest.fixture(scope="session")
def temporary_database():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set TEST_DATABASE_URL to run the PostgreSQL integration tests")
    url = make_url(dsn)
    if (
        url.drivername != "postgresql+psycopg" or not url.database
        or not (url.database == "pramaan_test" or url.database.startswith("pramaan_test_"))
        or url.query
    ):
        pytest.fail("TEST_DATABASE_URL must target a named pramaan_test PostgreSQL database without URL query overrides")

    @contextmanager
    def provision():
        # All migrations target a fresh database with a generated name. The
        # configured database is used only for administrative commands.
        name = f"pramaan_test_{uuid4().hex}"
        admin = create_engine(url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
        target = create_engine(url.set(database=name), poolclass=NullPool, hide_parameters=True)
        try:
            with admin.connect() as connection:
                with connection.connection.driver_connection.cursor() as cursor:
                    cursor.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
            try:
                yield target
            finally:
                target.dispose()
                with admin.connect() as connection:
                    with connection.connection.driver_connection.cursor() as cursor:
                        cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        finally:
            admin.dispose()

    return provision


@pytest.fixture(scope="session")
def migration_config():
    def configure(connection: Connection) -> Config:
        config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        config.attributes["connection"] = connection
        return config

    return configure


@pytest.fixture(scope="session")
def migrated_engine(temporary_database, migration_config) -> Iterator[Engine]:
    with temporary_database() as engine:
        with engine.connect() as connection:
            command.upgrade(migration_config(connection), "head")
        yield engine


@pytest.fixture
def db(migrated_engine) -> Iterator[Session]:
    with migrated_engine.connect() as connection, connection.begin() as transaction:
        with Session(connection) as session:
            yield session
        transaction.rollback()


@pytest.fixture
def source(db):
    item = SourceDocument(
        canonical_url="https://bank.example/synthetic",
        original_url="https://bank.example/synthetic?discovered=1",
        document_type=DocumentType.HTML,
    )
    db.add(item)
    db.flush()
    return item


@pytest.fixture
def document(source, db):
    version = DocumentVersion(
        source_document=source,
        version_number=1,
        content_hash="synthetic-hash-a",
        extracted_text="Résumé: synthetic excerpt.",
        extractor_version="fixture-1",
        crawled_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    db.add(version)
    db.flush()
    chunk = DocumentChunk(
        document_version=version,
        chunk_index=0,
        content="synthetic excerpt.",
        start_offset=8,
        end_offset=26,
        content_hash="synthetic-chunk-hash-a",
    )
    db.add(chunk)
    db.flush()
    return version, chunk


@pytest.fixture
def fact_version(db):
    fact = Fact(
        fact_type=FactType.FEE,
        entity_key="synthetic-demo",
        entity_name="Synthetic demo",
        attribute="periodic-fee",
        scope_key="example",
    )
    db.add(fact)
    version = FactVersion(fact=fact, version_number=1, value_type=ValueType.UNKNOWN)
    db.add(version)
    db.flush()
    return version
