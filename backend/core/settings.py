"""Typed application settings validated before database or cache connections initialize."""

import os
from typing import Literal, Optional
from urllib.parse import urlparse

from pydantic import BaseModel, Field, ValidationError, field_validator


def load_env_files() -> None:
    """Load .env from backend/ or repo root if present (without overriding real env vars)."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return

    core_dir = os.path.dirname(os.path.abspath(__file__))
    backend_dir = os.path.dirname(core_dir)
    root_dir = os.path.dirname(backend_dir)

    for path in (
        os.path.join(backend_dir, ".env"),
        os.path.join(root_dir, ".env"),
    ):
        if os.path.exists(path):
            load_dotenv(dotenv_path=path)
            break


def _parse_int_field(raw: Optional[str], default: int, field_name: str, *, minimum: int = 0) -> int:
    if raw is None or not str(raw).strip():
        return default
    try:
        val = int(str(raw).strip())
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an integer, got {raw!r}") from exc
    if val < minimum:
        raise ValueError(f"{field_name} must be >= {minimum}, got {val}")
    return val


def _parse_sample_rate(raw: Optional[str], default: float) -> float:
    if raw is None or not str(raw).strip():
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(0.0, min(1.0, val))


class AppSettings(BaseModel):
    database_url: str
    redis_url: str
    jwt_secret: str
    environment: str = "development"
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cors_origins: list[str] = Field(default_factory=list)
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_pool_timeout: int = Field(default=30, ge=1)
    db_pool_recycle: int = Field(default=300, ge=1)
    sentry_dsn: Optional[str] = None
    sentry_traces_sample_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    sentry_profiles_sample_rate: float = Field(default=0.05, ge=0.0, le=1.0)
    internal_api_key: Optional[str] = None
    upload_dir: Optional[str] = None

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("DATABASE_URL is required")
        if cleaned.startswith("postgres://"):
            cleaned = cleaned.replace("postgres://", "postgresql://", 1)
        parsed = urlparse(cleaned)
        if not parsed.scheme or (parsed.scheme.startswith("postgresql") and not parsed.hostname):
            raise ValueError("DATABASE_URL must be a valid database URL")
        return cleaned

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("REDIS_URL is required")
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"redis", "rediss", "unix"}:
            raise ValueError("REDIS_URL must use redis://, rediss://, or unix://")
        return cleaned

    @field_validator("jwt_secret")
    @classmethod
    def validate_jwt(cls, value: str) -> str:
        from core.security import validate_jwt_secret
        return validate_jwt_secret(value)

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, value: str) -> str:
        return (value or "development").strip().lower()

    @field_validator("cookie_samesite", mode="before")
    @classmethod
    def normalize_samesite(cls, value: Optional[str]) -> str:
        cleaned = (value or "lax").strip().lower()
        return cleaned if cleaned in {"lax", "strict", "none"} else "lax"

    @property
    def is_prod(self) -> bool:
        return self.environment == "production"

    @property
    def cookie_secure(self) -> bool:
        return self.is_prod or self.cookie_samesite == "none"


_CACHED_ENV_SNAPSHOT: Optional[tuple] = None
_CACHED_SETTINGS: Optional[AppSettings] = None


def validate_settings() -> AppSettings:
    """Parse and validate all required environment configuration immediately."""
    global _CACHED_ENV_SNAPSHOT, _CACHED_SETTINGS

    required_vars = ["DATABASE_URL", "JWT_SECRET", "REDIS_URL"]
    missing = [var for var in required_vars if not (os.getenv(var) or "").strip()]
    if missing:
        raise RuntimeError(f"CRITICAL_FAILURE // Missing required environment variables: {', '.join(missing)}")

    from utils.cors import get_allowed_origins
    try:
        allowed_origins = get_allowed_origins()
    except ValueError as cors_err:
        raise RuntimeError(f"CRITICAL_FAILURE // Invalid CORS configuration: {cors_err}") from cors_err

    try:
        settings = AppSettings(
            database_url=os.getenv("DATABASE_URL", ""),
            redis_url=os.getenv("REDIS_URL", ""),
            jwt_secret=os.getenv("JWT_SECRET", ""),
            environment=os.getenv("ENVIRONMENT", "development"),
            cookie_samesite=os.getenv("COOKIE_SAMESITE", "lax"),
            cors_origins=allowed_origins,
            db_pool_size=_parse_int_field(os.getenv("DB_POOL_SIZE"), 10, "DB_POOL_SIZE", minimum=1),
            db_max_overflow=_parse_int_field(os.getenv("DB_MAX_OVERFLOW"), 20, "DB_MAX_OVERFLOW", minimum=0),
            db_pool_timeout=_parse_int_field(os.getenv("DB_POOL_TIMEOUT"), 30, "DB_POOL_TIMEOUT", minimum=1),
            db_pool_recycle=_parse_int_field(os.getenv("DB_POOL_RECYCLE"), 300, "DB_POOL_RECYCLE", minimum=1),
            sentry_dsn=(os.getenv("SENTRY_DSN") or "").strip() or None,
            sentry_traces_sample_rate=_parse_sample_rate(os.getenv("SENTRY_TRACES_SAMPLE_RATE"), 0.1),
            sentry_profiles_sample_rate=_parse_sample_rate(os.getenv("SENTRY_PROFILES_SAMPLE_RATE"), 0.05),
            internal_api_key=(os.getenv("INTERNAL_API_KEY") or "").strip() or None,
            upload_dir=(os.getenv("UPLOAD_DIR") or "").strip() or None,
        )
    except ValidationError as exc:
        if any(err.get("loc") == ("jwt_secret",) for err in exc.errors()):
            raise RuntimeError(f"CRITICAL_FAILURE // Invalid JWT_SECRET: {exc}") from exc
        raise RuntimeError(f"CRITICAL_FAILURE // Invalid environment settings: {exc}") from exc
    except ValueError as exc:
        if "JWT_SECRET" in str(exc):
            raise RuntimeError(f"CRITICAL_FAILURE // Invalid JWT_SECRET: {exc}") from exc
        raise RuntimeError(f"CRITICAL_FAILURE // Invalid environment settings: {exc}") from exc

    _CACHED_ENV_SNAPSHOT = tuple(os.getenv(k) for k in required_vars + ["ENVIRONMENT", "COOKIE_SAMESITE", "CORS_ORIGINS", "CORS_ORIGIN", "DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT", "DB_POOL_RECYCLE"])
    _CACHED_SETTINGS = settings
    return settings


def get_settings() -> AppSettings:
    """Return validated typed settings, re-validating if relevant env vars changed."""
    snapshot = tuple(
        os.getenv(k)
        for k in (
            "DATABASE_URL",
            "JWT_SECRET",
            "REDIS_URL",
            "ENVIRONMENT",
            "COOKIE_SAMESITE",
            "CORS_ORIGINS",
            "CORS_ORIGIN",
            "DB_POOL_SIZE",
            "DB_MAX_OVERFLOW",
            "DB_POOL_TIMEOUT",
            "DB_POOL_RECYCLE",
        )
    )
    if _CACHED_SETTINGS is None or snapshot != _CACHED_ENV_SNAPSHOT:
        return validate_settings()
    return _CACHED_SETTINGS
