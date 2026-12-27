from contextlib import asynccontextmanager
import logging

from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Route

from app.config import get_settings
from app.database import Base, engine, ensure_schema_compatibility
import app.models  # noqa: F401 - registers SQLAlchemy models
from app.api.auth import router as auth_router
from app.api.commerce import router as commerce_router
from app.api.chat import router as chat_router
from app.mcp_server import create_mcp_asgi_app, mcp_lifespan

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    get_settings().validate_runtime_configuration()
    ensure_schema_compatibility()
    Base.metadata.create_all(bind=engine)
    async with mcp_lifespan():
        yield


app = FastAPI(title="Twiggy Genie API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().resolved_cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Authorization", "Content-Type", "X-Eval-Trace"],
)
app.include_router(auth_router)
app.include_router(commerce_router)
app.include_router(chat_router)
mcp_app = create_mcp_asgi_app()


class MCPDirectRoute:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        child_scope = dict(scope)
        child_scope["path"] = "/mcp/"
        child_scope["raw_path"] = b"/mcp/"
        child_scope["root_path"] = "/mcp"
        await self.app(child_scope, receive, send)


app.router.routes.insert(
    0,
    Route(
        "/mcp",
        endpoint=MCPDirectRoute(mcp_app),
        methods=["GET", "POST", "DELETE", "PATCH"],
    ),
)
app.mount("/mcp", mcp_app)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def check_database_connection() -> None:
    with engine.connect() as connection:
        connection.exec_driver_sql("SELECT 1")


@app.get("/api/health/ready")
def readiness() -> dict[str, str]:
    try:
        check_database_connection()
    except SQLAlchemyError as error:
        logger.error("Database readiness check failed (%s)", type(error).__name__)
        raise HTTPException(
            status_code=503,
            detail="Database is not ready",
        ) from None
    return {"status": "ready", "database": "ok"}
