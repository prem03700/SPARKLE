from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from sparkle.db.session import engine

router = APIRouter(tags=["system"])


@router.get("/health", operation_id="getHealth")
def health(request: Request) -> dict[str, str]:
    return {
        "status": "ok",
        "service": "sparkle-gen4-api",
        "version": request.app.version,
        "request_id": request.state.request_id,
    }


@router.get("/ready", operation_id="getReadiness")
def readiness() -> dict[str, str]:
    """Readiness includes the primary persistence dependency; liveness does not."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="database_unavailable") from exc
    return {"status": "ready", "database": "ok"}
