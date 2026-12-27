from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.exc import ArgumentError
from sqlalchemy.engine import URL, make_url

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_DEFAULT_CORS_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)
_DEFAULT_MCP_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


class Settings(BaseSettings):
    database_url: str = "sqlite:///./twiggy.db"
    gemini_api_keys: str = ""
    gemini_api_key: str = ""
    jwt_secret_key: str = ""
    jwt_algorithm: str = "HS256"
    app_env: str = "development"
    port: int = 8000
    confirmation_expiry_seconds: int = 900
    store_simulated_time: str = "13:00"
    gemini_model: str = "gemini-3.5-flash-lite"
    mcp_url: str = ""
    mcp_allowed_hosts: str = ""
    mcp_allowed_origins: str = ""
    mcp_issuer_url: str = ""
    mcp_resource_server_url: str = ""
    checkout_confirmation_encryption_key: str = ""
    cors_allowed_origins: str = ",".join(_DEFAULT_CORS_ORIGINS)

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def resolved_gemini_api_keys(self) -> list[str]:
        keys = []
        seen = set()
        for key in [*self.gemini_api_keys.split(","), self.gemini_api_key]:
            normalized = key.strip()
            if normalized and normalized not in seen:
                keys.append(normalized)
                seen.add(normalized)
        return keys

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().casefold() == "production"

    @staticmethod
    def _split_csv(value: str) -> list[str]:
        return [entry.strip() for entry in value.split(",") if entry.strip()]

    @property
    def resolved_database_url(self) -> URL:
        try:
            url = make_url(self.database_url)
        except ArgumentError:
            raise RuntimeError("DATABASE_URL must be a valid SQLAlchemy URL") from None

        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+psycopg")
        if self.is_production and url.drivername == "postgresql+psycopg":
            if "sslmode" not in url.query:
                url = url.update_query_dict({"sslmode": "require"})
        return url

    @property
    def resolved_mcp_url(self) -> str:
        configured_url = self.mcp_url.strip()
        if configured_url:
            return configured_url
        return f"http://127.0.0.1:{self.port}/mcp/"

    @property
    def resolved_mcp_issuer_url(self) -> str:
        configured_url = self.mcp_issuer_url.strip()
        if configured_url:
            return configured_url
        return f"http://127.0.0.1:{self.port}"

    @property
    def resolved_mcp_resource_server_url(self) -> str:
        configured_url = self.mcp_resource_server_url.strip()
        if configured_url:
            return configured_url
        return f"http://127.0.0.1:{self.port}/mcp/"

    @property
    def resolved_mcp_allowed_hosts(self) -> list[str]:
        configured_hosts = self._split_csv(self.mcp_allowed_hosts)
        if configured_hosts:
            if self.is_production:
                return list(dict.fromkeys([*configured_hosts, f"127.0.0.1:{self.port}"]))
            return configured_hosts
        return [
            f"localhost:{self.port}",
            f"127.0.0.1:{self.port}",
            "testserver",
        ]

    @property
    def resolved_mcp_allowed_origins(self) -> list[str]:
        configured_origins = self._split_csv(self.mcp_allowed_origins)
        if configured_origins:
            return configured_origins
        return list(_DEFAULT_MCP_ORIGINS)

    @property
    def resolved_cors_allowed_origins(self) -> list[str]:
        configured_origins = self._split_csv(self.cors_allowed_origins)
        if configured_origins:
            return configured_origins
        return list(_DEFAULT_CORS_ORIGINS)

    @staticmethod
    def _https_url_host(value: str, setting_name: str, *, origin_only: bool) -> str:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or "*" in parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or (origin_only and parsed.path not in {"", "/"})
        ):
            raise RuntimeError(f"{setting_name} must be an explicit HTTPS URL")
        return parsed.hostname.casefold()

    def validate_runtime_configuration(self) -> None:
        if len(self.jwt_secret_key.encode("utf-8")) < 32:
            raise RuntimeError(
                "JWT_SECRET_KEY must contain at least 32 bytes before starting the API"
            )
        if not 1 <= self.port <= 65535:
            raise RuntimeError("PORT must be between 1 and 65535")
        if self.confirmation_expiry_seconds <= 0:
            raise RuntimeError("CONFIRMATION_EXPIRY_SECONDS must be positive")
        if not self.is_production:
            return

        if not self.resolved_gemini_api_keys:
            raise RuntimeError("GEMINI_API_KEYS is required in production")
        if not self.checkout_confirmation_encryption_key.strip():
            raise RuntimeError(
                "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY is required in production"
            )
        try:
            Fernet(self.checkout_confirmation_encryption_key.strip().encode("utf-8"))
        except (TypeError, ValueError):
            raise RuntimeError(
                "CHECKOUT_CONFIRMATION_ENCRYPTION_KEY must be a valid Fernet key"
            ) from None

        database_url = self.resolved_database_url
        if (
            database_url.drivername != "postgresql+psycopg"
            or not database_url.host
            or not database_url.database
        ):
            raise RuntimeError(
                "Production DATABASE_URL must identify a PostgreSQL database using psycopg"
            )
        if self.store_simulated_time.strip().casefold() != "real":
            raise RuntimeError(
                "STORE_SIMULATED_TIME must be set to 'real' in production"
            )

        issuer_host = self._https_url_host(
            self.mcp_issuer_url.strip(), "MCP_ISSUER_URL", origin_only=True
        )
        resource_host = self._https_url_host(
            self.mcp_resource_server_url.strip(),
            "MCP_RESOURCE_SERVER_URL",
            origin_only=False,
        )
        resource_url = urlsplit(self.mcp_resource_server_url.strip())
        if resource_url.path.rstrip("/") != "/mcp":
            raise RuntimeError(
                "MCP_RESOURCE_SERVER_URL must point to the public /mcp/ endpoint"
            )

        allowed_hosts = self._split_csv(self.mcp_allowed_hosts)
        if not allowed_hosts or any("*" in host for host in allowed_hosts):
            raise RuntimeError(
                "MCP_ALLOWED_HOSTS must contain explicit production hostnames"
            )
        allowed_hostnames = set()
        for host in allowed_hosts:
            parsed_host = urlsplit(f"//{host}")
            if (
                not parsed_host.hostname
                or parsed_host.username
                or parsed_host.password
                or parsed_host.path
                or parsed_host.query
                or parsed_host.fragment
            ):
                raise RuntimeError(
                    "MCP_ALLOWED_HOSTS must contain hostnames, optionally with ports"
                )
            allowed_hostnames.add(parsed_host.hostname.casefold())
        if resource_host not in allowed_hostnames:
            raise RuntimeError(
                "MCP_ALLOWED_HOSTS must include the MCP resource server hostname"
            )
        if issuer_host not in allowed_hostnames:
            raise RuntimeError(
                "MCP_ALLOWED_HOSTS must include the MCP issuer hostname"
            )

        for setting_name, origins in (
            ("MCP_ALLOWED_ORIGINS", self._split_csv(self.mcp_allowed_origins)),
            ("CORS_ALLOWED_ORIGINS", self.resolved_cors_allowed_origins),
        ):
            if not origins or any("*" in origin for origin in origins):
                raise RuntimeError(
                    f"{setting_name} must contain explicit production origins"
                )
            for origin in origins:
                self._https_url_host(origin, setting_name, origin_only=True)

        configured_mcp_url = self.mcp_url.strip()
        if configured_mcp_url:
            mcp_url = urlsplit(configured_mcp_url)
            mcp_hostname = mcp_url.hostname
            is_loopback = mcp_hostname in {"127.0.0.1", "localhost"}
            if (
                mcp_url.scheme not in {"http", "https"}
                or not mcp_hostname
                or mcp_url.path.rstrip("/") != "/mcp"
                or mcp_url.username
                or mcp_url.password
                or mcp_url.query
                or mcp_url.fragment
                or (mcp_url.scheme != "https" and not is_loopback)
            ):
                raise RuntimeError(
                    "MCP_URL must identify an HTTPS /mcp/ endpoint unless it targets the local application process"
                )
            if not is_loopback and mcp_hostname.casefold() not in allowed_hostnames:
                raise RuntimeError(
                    "MCP_ALLOWED_HOSTS must include the configured MCP_URL hostname"
                )


@lru_cache
def get_settings() -> Settings:
    return Settings()

