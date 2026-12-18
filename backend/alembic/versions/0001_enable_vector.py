"""Provision pgvector for the domain schema.

Revision ID: 0001_enable_vector
Revises: None
"""
from alembic import op

revision = "0001_enable_vector"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")


def downgrade() -> None:
    # Other schemas or applications may depend on this database-wide extension.
    pass
