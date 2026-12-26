from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.database import (
    Base,
    engine,
    ensure_agent_schema,
    ensure_pending_claim_schema,
    ensure_sqlite_commerce_schema,
)
import app.models  # noqa: F401 - registers SQLAlchemy models
from app.api.auth import router as auth_router
from app.api.cart import router as cart_router
from app.api.chat import router as chat_router
from app.api.orders import router as orders_router
from app.api.restaurants import router as restaurant_router
from app.mcp_server.server import mcp_mount


@asynccontextmanager
async def lifespan(_: FastAPI):
    secret = get_settings().jwt_secret_key
    if len(secret.encode("utf-8")) < 32:
        raise RuntimeError(
            "JWT_SECRET_KEY must contain at least 32 bytes before starting the API"
        )
    ensure_sqlite_commerce_schema()
    ensure_agent_schema()
    Base.metadata.create_all(bind=engine)
    ensure_pending_claim_schema()
    async with mcp_mount.lifespan():
        yield


app = FastAPI(title="Twiggy Genie API", version="0.2.0", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(restaurant_router)
app.include_router(cart_router)
app.include_router(chat_router)
app.include_router(orders_router)
app.add_route("/mcp", mcp_mount, methods=["GET", "POST", "DELETE"])
app.mount("/mcp/", mcp_mount)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
