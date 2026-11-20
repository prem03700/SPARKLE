from contextlib import asynccontextmanager
import secrets
from pathlib import Path

from alembic.config import Config
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from alembic import command
from sparkle.api.v1.agents import router as agents_router
from sparkle.api.v1.health import router as health_router
from sparkle.api.v1.identity import router as identity_router
from sparkle.api.v1.conversations import router as conversations_router
from sparkle.api.v1.memory import router as memory_router
from sparkle.api.v1.intelligence import router as intelligence_router
from sparkle.api.v1.session import router as session_router
from sparkle.api.v1.governance import router as governance_router
from sparkle.api.v1.execution import router as execution_router
from sparkle.api.v1.knowledge import router as knowledge_router
from sparkle.core.config import settings
from sparkle.core.errors import SparkleError, sparkle_error_handler
from sparkle.core.logging import configure_logging
from sparkle.core.security import LocalBrowserBoundaryMiddleware
from sparkle.core.middleware import RequestContextMiddleware

configure_logging()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.ensure_data_directory()
    alembic_config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_config.attributes["database_url"] = settings.database_url
    command.upgrade(alembic_config, "head")
    configure_logging()
    yield
    gateway = getattr(_app.state, "intelligence", None)
    if gateway is not None:
        await gateway.aclose()
    from sparkle.execution.bootstrap import get_execution_engine
    if get_execution_engine.cache_info().currsize:
        execution_engine = get_execution_engine()
        await execution_engine.shutdown()
        execution_engine.journal.close()


app = FastAPI(
    title="SPARKLE Gen 4 API",
    version="0.2.0",
    description="Local-first personal AI operating ecosystem API.",
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)
app.state.browser_session_token = secrets.token_urlsafe(32)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
)
app.add_middleware(
    LocalBrowserBoundaryMiddleware,
    allowed_origins=settings.allowed_origins,
    allowed_hosts=settings.allowed_hosts,
)
app.add_middleware(RequestContextMiddleware)
app.add_exception_handler(SparkleError, sparkle_error_handler)
app.include_router(health_router, prefix="/api/v1")
app.include_router(agents_router, prefix="/api/v1")
app.include_router(intelligence_router, prefix="/api/v1")
app.include_router(session_router, prefix="/api/v1")
app.include_router(identity_router, prefix="/api/v1")
app.include_router(conversations_router, prefix="/api/v1")
app.include_router(memory_router, prefix="/api/v1")
app.include_router(governance_router, prefix="/api/v1")
app.include_router(execution_router, prefix="/api/v1")
app.include_router(knowledge_router, prefix="/api/v1")


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {"name": settings.app_name, "status": "available"}
