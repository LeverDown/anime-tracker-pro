import os
from typing import Optional


def get_allowed_origins() -> list[str]:
    """Return deduplicated allowed CORS origins from CORS_ORIGINS / CORS_ORIGIN."""
    raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    single_origin = os.getenv("CORS_ORIGIN", "")

    origins: list[str] = []
    for candidate in [*raw_origins.split(","), single_origin]:
        cleaned = candidate.strip().rstrip("/")
        if cleaned and cleaned not in origins:
            origins.append(cleaned)
    return origins


def resolve_cors_origin(request_origin: Optional[str]) -> Optional[str]:
    """Return request_origin if allowed, otherwise the primary configured origin."""
    allowed = get_allowed_origins()
    if request_origin:
        normalized = request_origin.strip().rstrip("/")
        if normalized in allowed:
            return normalized
    return allowed[0] if allowed else None
