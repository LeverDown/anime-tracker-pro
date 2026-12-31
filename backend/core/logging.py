"""Structured JSON logging with request/job correlation and secret/PII redaction."""

import contextvars
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
from typing import Any, Optional

_request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("request_id", default=None)
_job_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("job_id", default=None)

_STANDARD_RECORD_ATTRS = frozenset(logging.makeLogRecord({}).__dict__.keys()) | {"message", "asctime"}

_SENSITIVE_EXTRA_KEYS = frozenset({
    "password",
    "pass",
    "passwd",
    "token",
    "access_token",
    "refresh_token",
    "secret",
    "jwt",
    "jwt_secret",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "set-cookie",
    "x-internal-api-key",
    "proxy-authorization",
    "email",
    "username",
    "user_id",
    "identifier",
})

_URL_CREDS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://[^:\s/@]+:)([^@\s/]+)(@)")
_BEARER_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]+=*")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|access_token|refresh_token|jwt_secret|api_key|apikey|authorization|cookie|set-cookie|x-internal-api-key)(\s*[=:]\s*)([^\s,;'\"]+)"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def bind_request_id(request_id: Optional[str]) -> contextvars.Token:
    return _request_id_var.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id_var.reset(token)


def get_request_id() -> Optional[str]:
    return _request_id_var.get()


def bind_job_id(job_id: Optional[str]) -> contextvars.Token:
    return _job_id_var.set(job_id)


def reset_job_id(token: contextvars.Token) -> None:
    _job_id_var.reset(token)


def get_job_id() -> Optional[str]:
    return _job_id_var.get()


def redact_identifier(value: Optional[str]) -> str:
    """Return a non-reversible correlation tag for user/account identifiers."""
    if value is None:
        return "<anonymous>"
    cleaned = str(value).strip().lower()
    if not cleaned:
        return "<anonymous>"
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    return f"user:{digest}"


def redact_text(value: str) -> str:
    """Scrub URL credentials, bearer tokens, JWTs, secrets, and email addresses from text."""
    if not value:
        return value
    scrubbed = _URL_CREDS_RE.sub(r"\1[REDACTED]\3", value)
    scrubbed = _BEARER_RE.sub(r"\1[REDACTED]", scrubbed)
    scrubbed = _JWT_RE.sub("[REDACTED_JWT]", scrubbed)
    scrubbed = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", scrubbed)
    scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    return scrubbed


def _scrub_extra_value(key: str, value: Any) -> Any:
    key_lower = key.lower()
    if key_lower in _SENSITIVE_EXTRA_KEYS or any(
        s in key_lower for s in ("password", "token", "secret", "cookie", "authorization", "email")
    ):
        return "[REDACTED]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): _scrub_extra_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_extra_value(key, item) for item in value]
    return value


def redact_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip user-submitted inputs and scrub error strings from FastAPI validation errors."""
    sanitized = []
    for err in errors:
        entry = {
            "type": err.get("type"),
            "loc": err.get("loc"),
            "msg": redact_text(str(err.get("msg") or "")),
        }
        sanitized.append(entry)
    return sanitized


class JsonLogFormatter(logging.Formatter):
    """Render Python LogRecords as single-line JSON with request/job IDs and redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }

        request_id = getattr(record, "request_id", None) or get_request_id()
        if request_id:
            payload["request_id"] = request_id

        job_id = getattr(record, "job_id", None) or get_job_id()
        if job_id:
            payload["job_id"] = job_id

        for key, val in record.__dict__.items():
            if key in _STANDARD_RECORD_ATTRS or key in payload or key.startswith("_"):
                continue
            payload[key] = _scrub_extra_value(key, val)

        if record.exc_info:
            payload["exc_info"] = redact_text(self.formatException(record.exc_info))
        elif record.exc_text:
            payload["exc_info"] = redact_text(record.exc_text)

        return json.dumps(payload, default=str)


def configure_logging(level: Optional[str] = None) -> None:
    """Configure root logging to emit structured JSON lines without duplicating handlers."""
    raw_level = (level or os.getenv("LOG_LEVEL") or "INFO").strip().upper()
    numeric_level = getattr(logging, raw_level, logging.INFO)

    root = logging.getLogger()
    root.setLevel(numeric_level)

    formatter = JsonLogFormatter()
    existing = [h for h in root.handlers if getattr(h, "_anihub_json_handler", False)]
    if existing:
        for handler in existing:
            handler.setFormatter(formatter)
            handler.setLevel(numeric_level)
        return

    handler = logging.StreamHandler()
    handler._anihub_json_handler = True  # type: ignore[attr-defined]
    handler.setLevel(numeric_level)
    handler.setFormatter(formatter)
    root.addHandler(handler)
