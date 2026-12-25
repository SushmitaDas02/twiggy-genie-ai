from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    database_url: str = "sqlite:///./twiggy.db"
    gemini_api_key: str = ""
    mcp_bearer_token: str = ""
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    mcp_issuer_url: str = "http://127.0.0.1:8000"
    mcp_resource_server_url: str = "http://127.0.0.1:8000/mcp"
    confirmation_expiry_minutes: int = Field(default=10, gt=0)
    app_env: str = "development"

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()

