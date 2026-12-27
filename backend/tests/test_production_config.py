import pytest
from cryptography.fernet import Fernet

from app.config import Settings
from app.mcp_server.server import create_auth_settings, create_transport_security_settings


def production_settings(**overrides) -> Settings:
    values = {
        "app_env": "production",
        "database_url": "postgresql://twiggy:secret@db.example.test/twiggy",
        "jwt_secret_key": "test-production-signing-secret-long-enough",
        "gemini_api_keys": "key-one,key-two",
        "checkout_confirmation_encryption_key": Fernet.generate_key().decode("ascii"),
        "store_simulated_time": "real",
        "port": 10000,
        "mcp_url": "",
        "mcp_allowed_hosts": "twiggy-api.onrender.com",
        "mcp_allowed_origins": "https://twiggy.vercel.app",
        "mcp_issuer_url": "https://twiggy-api.onrender.com",
        "mcp_resource_server_url": "https://twiggy-api.onrender.com/mcp/",
        "cors_allowed_origins": "https://twiggy.vercel.app",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_local_settings_resolve_exact_hosts_and_mcp_endpoint():
    settings = Settings(_env_file=None, port=8001)

    assert str(settings.resolved_database_url) == "sqlite:///./twiggy.db"
    assert settings.resolved_mcp_url == "http://127.0.0.1:8001/mcp/"
    assert settings.resolved_mcp_allowed_hosts == [
        "localhost:8001",
        "127.0.0.1:8001",
        "testserver",
    ]
    assert settings.resolved_mcp_allowed_origins == [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]


def test_production_database_uses_psycopg_and_requires_ssl():
    settings = production_settings()

    assert settings.resolved_database_url.drivername == "postgresql+psycopg"
    assert settings.resolved_database_url.query["sslmode"] == "require"
    settings.validate_runtime_configuration()


def test_production_mcp_url_can_use_the_allowlisted_public_endpoint():
    settings = production_settings(
        mcp_url="https://twiggy-api.onrender.com/mcp/"
    )

    assert settings.resolved_mcp_url == "https://twiggy-api.onrender.com/mcp/"
    settings.validate_runtime_configuration()


def test_explicit_postgresql_ssl_mode_is_preserved():
    settings = production_settings(
        database_url="postgresql://twiggy:secret@db.example.test/twiggy?sslmode=verify-full"
    )

    assert settings.resolved_database_url.query["sslmode"] == "verify-full"


def test_production_mcp_settings_advertise_configured_urls_without_wildcards():
    settings = production_settings()
    transport = create_transport_security_settings(settings)
    auth = create_auth_settings(settings)

    assert transport.enable_dns_rebinding_protection is True
    assert transport.allowed_hosts == [
        "twiggy-api.onrender.com",
        "127.0.0.1:10000",
    ]
    assert transport.allowed_origins == ["https://twiggy.vercel.app"]
    assert str(auth.issuer_url) == "https://twiggy-api.onrender.com/"
    assert str(auth.resource_server_url) == "https://twiggy-api.onrender.com/mcp/"
    assert auth.validate_token_resource is False


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"mcp_allowed_hosts": "*.onrender.com"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_origins": "https://*.vercel.app"}, "MCP_ALLOWED_ORIGINS"),
        ({"mcp_resource_server_url": "http://twiggy-api.onrender.com/mcp/"}, "HTTPS"),
        ({"cors_allowed_origins": "https://*"}, "CORS_ALLOWED_ORIGINS"),
        ({"store_simulated_time": "13:00"}, "STORE_SIMULATED_TIME"),
    ],
)
def test_production_rejects_unsafe_or_incomplete_configuration(override, message):
    settings = production_settings(**override)

    with pytest.raises(RuntimeError, match=message):
        settings.validate_runtime_configuration()


def test_production_requires_valid_encryption_key():
    settings = production_settings(checkout_confirmation_encryption_key="not-a-fernet-key")

    with pytest.raises(RuntimeError, match="valid Fernet key"):
        settings.validate_runtime_configuration()
