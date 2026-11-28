"""Application settings loaded from environment variables (and an optional .env file).

Every secret (database credentials, JWT signing key, ...) comes from the environment.
Nothing sensitive is hard-coded here; defaults are only safe, non-secret values.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_SECRETS = {"change-me", "changeme", "secret", "replace-with-a-long-random-secret"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Application -------------------------------------------------------
    app_name: str = "StockFlow"
    app_version: str = "1.0.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"

    # --- Database ----------------------------------------------------------
    database_url: str = Field(
        ..., description="SQLAlchemy URL, e.g. postgresql+psycopg://user:pass@host:5432/db"
    )
    database_pool_size: int = Field(default=10, ge=1, le=100)
    database_max_overflow: int = Field(default=20, ge=0, le=200)
    database_echo: bool = False

    # --- Cache / Redis -----------------------------------------------------
    cache_backend: Literal["redis", "memory", "none"] = "redis"
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = Field(default=300, ge=1)
    report_cache_ttl_seconds: int = Field(default=60, ge=1)

    # --- Authentication ----------------------------------------------------
    jwt_secret_key: SecretStr = Field(..., description="HMAC key used to sign access tokens")
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "stockflow-api"
    access_token_expire_minutes: int = Field(default=15, ge=1, le=24 * 60)
    refresh_token_expire_days: int = Field(default=7, ge=1, le=90)
    allow_public_registration: bool = False

    # Argon2id parameters (defaults follow argon2-cffi's recommended profile).
    argon2_time_cost: int = Field(default=3, ge=1)
    argon2_memory_cost_kib: int = Field(default=65536, ge=1024)
    argon2_parallelism: int = Field(default=4, ge=1)

    # --- HTTP / security ---------------------------------------------------
    cors_origins: str = Field(
        default="",
        description="Comma-separated list of allowed origins, e.g. http://localhost:3000",
    )
    max_request_body_bytes: int = Field(default=1_048_576, ge=1024)
    rate_limit_enabled: bool = True
    auth_rate_limit_requests: int = Field(default=10, ge=1)
    auth_rate_limit_window_seconds: int = Field(default=60, ge=1)

    # --- Logging -----------------------------------------------------------
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True

    # --- Development seed (never used in production) -------------------------
    seed_demo_password: SecretStr | None = None

    # --- Business ----------------------------------------------------------
    low_stock_alert_cooldown_seconds: int = Field(default=3600, ge=0)

    @field_validator("database_url")
    @classmethod
    def _postgres_only(cls, value: str) -> str:
        if not value.startswith("postgresql"):
            raise ValueError(
                "StockFlow requires a PostgreSQL database_url (postgresql+psycopg://...)"
            )
        return value

    @model_validator(mode="after")
    def _validate_secrets(self) -> "Settings":
        secret = self.jwt_secret_key.get_secret_value()
        if len(secret) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters long")
        if self.environment == "production":
            lowered = secret.lower()
            if lowered in _PLACEHOLDER_SECRETS or "change" in lowered or "replace-with" in lowered:
                raise ValueError("JWT_SECRET_KEY still contains a placeholder value")
            if self.debug:
                raise ValueError("DEBUG must be false in production")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
