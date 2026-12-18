from alembic import command
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text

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
        check_state("0003_finalize_history_guards", extension=True, domain_tables=domain_tables)
        command.check(config)
        connection.rollback()

        command.downgrade(config, "0001_enable_vector")
        check_state("0001_enable_vector", extension=True, domain_tables=set())
        command.upgrade(config, "head")
        check_state("0003_finalize_history_guards", extension=True, domain_tables=domain_tables)
        command.downgrade(config, "base")
        check_state(None, extension=True, domain_tables=set())

        command.upgrade(config, "head")
        check_state("0003_finalize_history_guards", extension=True, domain_tables=domain_tables)
        command.check(config)
