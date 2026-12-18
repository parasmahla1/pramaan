import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import engine

logger = logging.getLogger(__name__)


def initialize_database() -> None:
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    except SQLAlchemyError:
        logger.error("Database initialization failed")
        raise

    logger.info("Database initialized; pgvector extension is available")


if __name__ == "__main__":
    initialize_database()
