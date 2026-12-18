import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import APP_VERSION, settings
from app.db.session import get_db
from app.schemas.health import DatabaseHealthResponse, HealthResponse

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get(
    "",
    response_model=HealthResponse,
    summary="Application health",
    description="Reports whether the API process is responsive.",
)
async def health_check() -> HealthResponse:
    return HealthResponse(
        status="ok",
        app_name=settings.app_name,
        version=APP_VERSION,
    )


@router.get(
    "/db",
    response_model=DatabaseHealthResponse,
    responses={503: {"description": "Database is unavailable"}},
    summary="Database health",
    description="Executes a query against PostgreSQL to verify connectivity.",
)
def database_health_check(
    db: Annotated[Session, Depends(get_db)],
) -> DatabaseHealthResponse:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning(
            "Database health check failed",
            extra={"error_type": type(exc).__name__},
        )
        raise HTTPException(
            status_code=503,
            detail="Database unavailable",
        ) from exc

    return DatabaseHealthResponse(status="ok", database="connected")
