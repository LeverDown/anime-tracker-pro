import os
from typing import Optional
from urllib.parse import urlparse


def get_allowed_origins() -> list[str]:
    """Return deduplicated allowed CORS origins from CORS_ORIGINS / CORS_ORIGIN.

    Rejects wildcard origins because Access-Control-Allow-Credentials is enabled.
    """
    raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
    single_origin = os.getenv("CORS_ORIGIN", "")

    origins: list[str] = []
    for candidate in [*raw_origins.split(","), single_origin]:
        cleaned = candidate.strip().rstrip("/")
        if not cleaned:
            continue
        if "*" in cleaned:
            raise ValueError(
                f"Wildcard CORS origin '{cleaned}' is not permitted when credentials are enabled."
            )
        if cleaned not in origins:
            origins.append(cleaned)
    return origins


def resolve_cors_origin(request_origin: Optional[str]) -> Optional[str]:
    """Return the canonical allowed origin iff request_origin matches the allowlist, else None."""
    allowed = get_allowed_origins()
    if not request_origin:
        return None
    normalized = request_origin.strip().rstrip("/").lower()
    if not normalized or normalized == "null":
        return None
    allowed_map = {origin.lower(): origin for origin in allowed}
    return allowed_map.get(normalized)


def is_origin_allowed(request_origin: Optional[str]) -> bool:
    return resolve_cors_origin(request_origin) is not None


def extract_origin_from_referer(referer: Optional[str]) -> Optional[str]:
    if not referer:
        return None
    try:
        parsed = urlparse(referer.strip())
    except Exception:
        return None
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    return None
