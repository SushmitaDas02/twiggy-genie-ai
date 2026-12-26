from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    database_url: str = "sqlite:///./twiggy.db"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_seconds: float = Field(default=30, gt=0)
    gemini_max_tool_iterations: int = Field(default=8, ge=1, le=20)
    gemini_max_tool_calls: int = Field(default=8, ge=1, le=40)
    agent_claim_lease_seconds: int = Field(default=120, ge=10, le=900)
    mcp_server_url: str = "http://127.0.0.1:8000/mcp"
    checkout_confirmation_encryption_key: str = ""
    mcp_bearer_token: str = ""
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    mcp_issuer_url: str = "http://127.0.0.1:8000"
    mcp_resource_server_url: str = "http://127.0.0.1:8000/mcp"
    confirmation_expiry_minutes: int = Field(default=10, gt=0)
    order_accept_delay_seconds: float = Field(
        default=15,
        ge=0,
        allow_inf_nan=False,
    )
    order_preparing_delay_seconds: float = Field(
        default=30,
        ge=0,
        allow_inf_nan=False,
    )
    order_dispatch_delay_seconds: float = Field(
        default=60,
        ge=0,
        allow_inf_nan=False,
    )
    order_delivery_delay_seconds: float = Field(
        default=90,
        ge=0,
        allow_inf_nan=False,
    )
    order_simulator_poll_seconds: float = Field(
        default=1,
        gt=0,
        allow_inf_nan=False,
    )
    app_env: str = "development"

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

