import os
import re
import sys
import json
import math
import asyncio
from datetime import datetime, timedelta, timezone
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

# Ensure the backend directory is on sys.path before loading settings or local modules
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from core.settings import load_env_files, validate_settings
from core.logging import (
    bind_request_id,
    configure_logging,
    redact_identifier,
    redact_validation_errors,
    reset_request_id,
)

load_env_files()
_startup_settings = validate_settings()
configure_logging()

import hmac
import logging
import uuid
import sentry_sdk

logger = logging.getLogger(__name__)
from enum import Enum
from fastapi import FastAPI, HTTPException, File, UploadFile, BackgroundTasks, Response, Request, Depends, status, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from routes.events import router as events_router
from sqlalchemy import text
from sqlalchemy import func
from typing import List, Optional, Any, Union
from contextlib import asynccontextmanager
from arq import create_pool
from arq.connections import RedisSettings

import database as db
import anilist as al
from core.metadata_engine import MetadataEngine
from core.security import get_current_user, get_optional_current_user
from core.worker import enqueue_debounced_job
from utils.cors import extract_origin_from_referer, get_allowed_origins, is_origin_allowed
from utils.image_utils import upscale_image_url
from utils.rate_limiter import anilist_limiter  # Phase 2: shared rate limiter

IS_PROD = _startup_settings.is_prod
COOKIE_SAMESITE = _startup_settings.cookie_samesite
COOKIE_SECURE = _startup_settings.cookie_secure
logger.info(
    "Service environment configured (mode=%s, cookie_secure=%s, samesite=%s)",
    "production" if IS_PROD else "development",
    COOKIE_SECURE,
    COOKIE_SAMESITE,
)

def _parse_sentry_sample_rate(env_var: str, default: float) -> float:
    raw = os.getenv(env_var)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    return max(0.0, min(1.0, val))


_SENSITIVE_TELEMETRY_KEYS = {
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
}


def _scrub_telemetry_mapping(obj: Any) -> Any:
    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            key_lower = str(k).lower()
            if key_lower in _SENSITIVE_TELEMETRY_KEYS or any(
                s in key_lower for s in ("password", "token", "secret", "cookie", "authorization")
            ):
                cleaned[k] = "[Filtered]"
            else:
                cleaned[k] = _scrub_telemetry_mapping(v)
        return cleaned
    if isinstance(obj, list):
        return [_scrub_telemetry_mapping(item) for item in obj]
    return obj


def _scrub_sentry_event(event: dict, hint: Any = None) -> dict:
    if not isinstance(event, dict):
        return event
    req = event.get("request")
    if isinstance(req, dict):
        if "cookies" in req:
            req["cookies"] = "[Filtered]"
        if isinstance(req.get("headers"), dict):
            req["headers"] = _scrub_telemetry_mapping(req["headers"])
        if "data" in req:
            req["data"] = _scrub_telemetry_mapping(req["data"])
        if isinstance(req.get("query_string"), str):
            req["query_string"] = re.sub(
                r"(?i)(token|password|secret|key)=([^&\s]+)",
                r"\1=[Filtered]",
                req["query_string"],
            )
    user = event.get("user")
    if isinstance(user, dict):
        user.pop("email", None)
        user.pop("ip_address", None)
    if "extra" in event:
        event["extra"] = _scrub_telemetry_mapping(event["extra"])
    return event


# Initialize Sentry (env DSN, PII disabled, bounded sample rates, credential/cookie scrubbing)
sentry_dsn = os.getenv("SENTRY_DSN")
if sentry_dsn:
    sentry_sdk.init(
        dsn=sentry_dsn,
        send_default_pii=False,
        traces_sample_rate=_parse_sentry_sample_rate("SENTRY_TRACES_SAMPLE_RATE", 0.1),
        profiles_sample_rate=_parse_sentry_sample_rate("SENTRY_PROFILES_SAMPLE_RATE", 0.05),
        before_send=_scrub_sentry_event,
        before_send_transaction=_scrub_sentry_event,
    )
    logger.info("Sentry backend monitoring initialized (PII disabled)")
else:
    logger.info("Sentry DSN not found; monitoring disabled")



@asynccontextmanager
async def lifespan(app: FastAPI):
    # --- Startup Logic ---
    # 1. Re-validate typed settings (runtime overrides / secrets / CORS allowlist)
    runtime_settings = validate_settings()

    # 2. ARQ Redis Pool (schema migrations run externally via one-shot migrate service)
    app.state.arq_pool = await create_pool(RedisSettings.from_dsn(runtime_settings.redis_url))
    logger.info("ARQ Redis pool initialized")

    yield

    # --- Shutdown Logic ---
    if hasattr(app.state, 'arq_pool'):
        await app.state.arq_pool.aclose()
        logger.info("ARQ Redis pool closed")


limiter_storage_uri = _startup_settings.redis_url

DEFAULT_TRUSTED_PROXY_IPS = "127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"


def _parse_trusted_proxy_networks():
    import ipaddress
    raw = os.getenv("TRUSTED_PROXY_IPS") or os.getenv("FORWARDED_ALLOW_IPS") or DEFAULT_TRUSTED_PROXY_IPS
    nets = []
    for part in raw.split(","):
        candidate = part.strip()
        if not candidate or candidate == "*":
            continue
        try:
            nets.append(ipaddress.ip_network(candidate, strict=False))
        except ValueError:
            continue
    return nets


def _is_trusted_proxy_ip(host: Optional[str], trusted_nets: list) -> bool:
    import ipaddress
    if not host:
        return False
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return any(addr in net for net in trusted_nets)


def _get_client_ip(request: Request) -> str:
    """Resolve client IP from X-Forwarded-For/X-Real-IP only when direct peer is a known trusted proxy."""
    import ipaddress
    direct_host = request.client.host if request.client else "unknown"
    trusted_nets = _parse_trusted_proxy_networks()
    if not _is_trusted_proxy_ip(direct_host, trusted_nets):
        return direct_host

    xff = request.headers.get("X-Forwarded-For") or request.headers.get("x-forwarded-for")
    if xff:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        for hop in reversed(hops):
            host = hop
            if host.startswith("[") and "]" in host:
                host = host[1:host.index("]")]
            elif host.count(":") == 1:
                host = host.rsplit(":", 1)[0]
            try:
                ipaddress.ip_address(host)
            except ValueError:
                continue
            if not _is_trusted_proxy_ip(host, trusted_nets):
                return host
        if hops:
            return hops[0]

    x_real_ip = request.headers.get("X-Real-IP") or request.headers.get("x-real-ip")
    if x_real_ip:
        try:
            return str(ipaddress.ip_address(x_real_ip.strip()))
        except ValueError:
            pass
    return direct_host


def _rate_limit_by_user_or_ip(request: Request) -> str:
    user = getattr(request.state, "current_user", None)
    if user:
        return f"user:{user.lower()}"
    return f"ip:{_get_client_ip(request)}"


limiter = Limiter(
    key_func=_get_client_ip,
    storage_uri=limiter_storage_uri,
    key_prefix="rl",
    in_memory_fallback_enabled=not IS_PROD,
)
app = FastAPI(title="Anime Tracker API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UNSAFE_HTTP_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")


def _get_or_create_request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if existing:
        return existing
    raw_header = (request.headers.get("x-request-id") or "").strip()
    req_id = raw_header if _REQUEST_ID_RE.fullmatch(raw_header) else uuid.uuid4().hex
    request.state.request_id = req_id
    return req_id


@app.middleware("http")
async def csrf_and_cors_guard(request: Request, call_next):
    request_id = _get_or_create_request_id(request)
    req_token = bind_request_id(request_id)
    try:
        if request.method.upper() in UNSAFE_HTTP_METHODS:
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            raw_origin = request.headers.get("origin")
            raw_referer = request.headers.get("referer")

            if raw_origin is not None:
                if not is_origin_allowed(raw_origin):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF validation failed: Origin not allowed.", "request_id": request_id},
                        headers={"X-Request-Id": request_id},
                    )
            elif raw_referer is not None:
                referer_origin = extract_origin_from_referer(raw_referer)
                if not is_origin_allowed(referer_origin):
                    return JSONResponse(
                        status_code=403,
                        content={"detail": "CSRF validation failed: Referer origin not allowed.", "request_id": request_id},
                        headers={"X-Request-Id": request_id},
                    )
            elif sec_fetch_site == "cross-site":
                return JSONResponse(
                    status_code=403,
                    content={"detail": "CSRF validation failed: Cross-site request not allowed.", "request_id": request_id},
                    headers={"X-Request-Id": request_id},
                )
            elif (
                COOKIE_SAMESITE == "none"
                and (request.cookies.get("access_token") or request.cookies.get("refresh_token"))
            ):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "CSRF validation failed: Origin header required.", "request_id": request_id},
                    headers={"X-Request-Id": request_id},
                )

        response = await call_next(request)
        response.headers.setdefault("X-Request-Id", request_id)
        if (
            "access-control-allow-origin" not in response.headers
            and "access-control-allow-credentials" in response.headers
        ):
            del response.headers["access-control-allow-credentials"]
        return response
    finally:
        reset_request_id(req_token)

from fastapi.staticfiles import StaticFiles

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.abspath(os.getenv("UPLOAD_DIR") or os.path.join(BASE_DIR, "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.include_router(events_router, prefix="/api/events")
 
@app.get("/")
@app.get("//")
async def root():
    return {"message": "SENTRY_PURGE_COMPLETE_BACKEND_READY_001"}

HEALTH_CHECK_TIMEOUT_SECONDS = max(0.2, min(10.0, float(os.getenv("HEALTH_CHECK_TIMEOUT_SECONDS", "2.0"))))


def _check_database_ready_sync() -> bool:
    with db.get_db() as session:
        session.execute(text("SELECT 1"))
    return True


@app.get("/health")
@app.get("/health/live")
def health_check():
    """Lightweight liveness probe confirming the API process is responsive."""
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/health/ready")
@app.get("/ready")
async def readiness_check():
    """Readiness probe verifying Postgres and Redis connectivity within bounded timeouts."""
    checks = {"database": "unavailable", "redis": "unavailable"}

    try:
        await asyncio.wait_for(asyncio.to_thread(_check_database_ready_sync), timeout=HEALTH_CHECK_TIMEOUT_SECONDS)
        checks["database"] = "ok"
    except asyncio.TimeoutError:
        checks["database"] = "timeout"
    except Exception as exc:
        logger.warning("Readiness DB check failed: %s", type(exc).__name__)
        checks["database"] = "unavailable"

    try:
        pong = await asyncio.wait_for(al.cache.redis_client.ping(), timeout=HEALTH_CHECK_TIMEOUT_SECONDS)
        checks["redis"] = "ok" if pong else "unavailable"
    except asyncio.TimeoutError:
        checks["redis"] = "timeout"
    except Exception as exc:
        logger.warning("Readiness Redis check failed: %s", type(exc).__name__)
        checks["redis"] = "unavailable"

    all_ok = checks["database"] == "ok" and checks["redis"] == "ok"
    payload = {
        "status": "ready" if all_ok else "not_ready",
        "checks": checks,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return JSONResponse(status_code=200 if all_ok else 503, content=payload)


# ── Phase 1: Internal API-health metrics endpoint ─────────────────────────────
@app.get("/internal/api-health")
def api_health(request: Request):
    """Internal metrics endpoint — protected by INTERNAL_API_KEY env var."""
    expected_key = os.getenv("INTERNAL_API_KEY", "")
    provided_key = request.headers.get("X-Internal-Api-Key", "")
    if (
        not expected_key
        or not provided_key
        or not hmac.compare_digest(
            provided_key.encode("utf-8"),
            expected_key.encode("utf-8"),
        )
    ):
        raise HTTPException(status_code=403, detail="Forbidden")

    from utils.fallback_logger import (
        parse_fallback_log_last_hour,
        get_active_degradation_alerts,
    )

    log_summary = parse_fallback_log_last_hour()
    return {
        "fallback_events_last_hour": log_summary["total"],
        "fallback_breakdown": log_summary["breakdown"],
        "degradation_alerts_active": get_active_degradation_alerts(),
        "cache_hit_rate": "N/A",  # Extend here if instrumentation is added
    }

MAX_UPLOAD_SIZE = 5 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 64 * 1024


def _upload_rate_limit_key(request: Request) -> str:
    return _rate_limit_by_user_or_ip(request)


def _detect_image_extension(header: bytes) -> Optional[str]:
    """Identify supported image format strictly from magic bytes."""
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"GIF87a") or header.startswith(b"GIF89a"):
        return ".gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return ".webp"
    return None


@app.post("/api/upload")
@limiter.limit("10/minute", key_func=_upload_rate_limit_key)
async def upload_image(
    request: Request,
    file: UploadFile = File(...),
    current_user: str = Depends(get_current_user),
):
    head_chunks: list[bytes] = []
    head_len = 0
    while head_len < 12:
        chunk = await file.read(UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        head_chunks.append(chunk)
        head_len += len(chunk)
        if head_len > MAX_UPLOAD_SIZE:
            raise HTTPException(status_code=413, detail="Image must be under 5 MB")

    head_bytes = b"".join(head_chunks)
    if head_len == 0:
        raise HTTPException(status_code=400, detail="Empty file upload is not allowed")

    detected_ext = _detect_image_extension(head_bytes)
    if not detected_ext:
        raise HTTPException(status_code=400, detail="Unsupported or invalid image file")

    upload_dir = os.path.abspath(UPLOAD_DIR)
    os.makedirs(upload_dir, exist_ok=True)
    new_filename = f"{uuid.uuid4()}{detected_ext}"
    temp_path = os.path.join(upload_dir, f".tmp-{uuid.uuid4()}")
    final_path = os.path.join(upload_dir, new_filename)

    total_bytes = head_len
    try:
        with open(temp_path, "wb") as f:
            f.write(head_bytes)
            while True:
                remaining = MAX_UPLOAD_SIZE - total_bytes
                chunk = await file.read(min(UPLOAD_CHUNK_SIZE, remaining + 1))
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > MAX_UPLOAD_SIZE:
                    raise HTTPException(status_code=413, detail="Image must be under 5 MB")
                f.write(chunk)
        os.replace(temp_path, final_path)
        db.record_uploaded_file(new_filename, current_user)
    except BaseException:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        if os.path.exists(final_path):
            try:
                os.remove(final_path)
            except OSError:
                pass
        raise

    return {"url": f"/uploads/{new_filename}"}
 

from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    logger.warning(
        "Request validation error (path=%s errors=%s)",
        request.url.path,
        redact_validation_errors(exc.errors()),
    )
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(exc.errors())})


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    request_id = _get_or_create_request_id(request)
    logger.exception(
        "Unhandled error (request_id=%s method=%s path=%s): %s",
        request_id,
        request.method,
        request.url.path,
        exc,
    )
    sentry_sdk.capture_exception(exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred.", "request_id": request_id},
        headers={"X-Request-Id": request_id},
    )


from core.security import (
    ACCESS_TOKEN_EXPIRE_SECONDS,
    ALGORITHM,
    REFRESH_TOKEN_EXPIRE_SECONDS,
    consume_refresh_token,
    create_access_token,
    create_refresh_token,
    get_current_user,
    get_signing_secret,
    get_token_max_age,
    is_token_revoked,
    revoke_token,
    verify_password,
)
import jwt
from sqlalchemy.exc import SQLAlchemyError
from utils.cache_manager import CacheUnavailableError, cache

# --- Auth Models ---
class UserRegister(BaseModel):
    username: str
    password: str
    email: str

class UserLogin(BaseModel):
    username: str
    password: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

# Track failed login attempts via Redis cache manager
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,32}$")
EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")


def validate_registration_input(username: str, password: str, email: str) -> tuple[str, str]:
    """Validate username, email, and password constraints on registration only."""
    clean_username = (username or "").strip()
    clean_email = (email or "").strip().lower()

    if not USERNAME_PATTERN.fullmatch(clean_username):
        raise HTTPException(
            status_code=400,
            detail="Username must be 3-32 characters using only letters, numbers, underscores, or hyphens.",
        )

    if len(clean_email) > 254 or not EMAIL_PATTERN.fullmatch(clean_email):
        raise HTTPException(
            status_code=400,
            detail="Enter a valid email address.",
        )

    if not password or len(password) < 8:
        raise HTTPException(
            status_code=400,
            detail="Password must be at least 8 characters long.",
        )

    if len(password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=400,
            detail="Password must be at most 72 bytes in UTF-8.",
        )

    return clean_username, clean_email


@app.post("/api/auth/register")
@limiter.limit("5/minute")
def register(user: UserRegister, request: Request):
    clean_username, clean_email = validate_registration_input(
        user.username, user.password, user.email
    )
    success = db.add_user(clean_username, user.password, clean_email)
    if success:
        return {"message": "User created successfully"}
    raise HTTPException(status_code=400, detail="Username or email already exists")

LOGIN_BACKOFF_THRESHOLD = 5
LOGIN_BACKOFF_BASE_SECONDS = 30
LOGIN_BACKOFF_MAX_SECONDS = 1800


def _resolve_login_backoff_keys(identifier: str) -> list[str]:
    clean = (identifier or "").strip().lower()
    keys = [clean] if clean else []
    if not clean:
        return keys
    try:
        with db.get_db() as session:
            user_row = (
                session.query(db.User.username, db.User.email)
                .filter(
                    (func.lower(db.User.username) == clean)
                    | (func.lower(db.User.email) == clean)
                )
                .first()
            )
            if user_row:
                raw_uname = getattr(user_row, "username", None)
                if not isinstance(raw_uname, str):
                    raw_uname = user_row[0] if hasattr(user_row, "__len__") and len(user_row) > 0 and isinstance(user_row[0], str) else None
                raw_uemail = getattr(user_row, "email", None)
                if not isinstance(raw_uemail, str):
                    raw_uemail = user_row[1] if hasattr(user_row, "__len__") and len(user_row) > 1 and isinstance(user_row[1], str) else None
                for cand in (raw_uname, raw_uemail):
                    if isinstance(cand, str):
                        c = cand.strip().lower()
                        if c and c not in keys:
                            keys.append(c)
    except Exception:
        pass
    return keys


@app.post("/api/auth/login")
@limiter.limit("10/minute")
def login(user: UserLogin, request: Request, response: Response):
    import time as _time
    identifier = (user.username or "").strip()
    redacted_actor = redact_identifier(identifier)
    logger.info("Auth login attempt (%s)", redacted_actor)
    account_keys = _resolve_login_backoff_keys(identifier)
    now_ts = _time.time()

    for acct_key in account_keys:
        lock_state = cache.get_sync(f"login_lock:{acct_key}")
        if isinstance(lock_state, dict):
            locked_until = lock_state.get("locked_until", 0)
            if isinstance(locked_until, (int, float)) and locked_until > now_ts:
                retry_after = max(1, int(locked_until - now_ts))
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed login attempts. Please wait before trying again.",
                    headers={"Retry-After": str(retry_after)},
                )

    is_valid, needs_rehash, canonical_username = db.login_user(identifier, user.password)

    if is_valid and canonical_username:
        redacted_user = redact_identifier(canonical_username)
        logger.info("Auth login succeeded (%s)", redacted_user)

        # SEC-004: Automatic Upgrade from Legacy SHA-256
        if needs_rehash:
            from core.security import hash_password
            new_hash = hash_password(user.password)
            with db.get_db() as session:
                session.query(db.User).filter(db.User.username == canonical_username).update({"password": new_hash})
                session.commit()
            sentry_sdk.capture_message(f"Security: Upgraded legacy hash for {redacted_user}", level="info")

        # Reset counters & per-account backoff on success
        clear_keys = set(account_keys) | {canonical_username.lower()}
        for k in clear_keys:
            cache.delete_sync(f"login_fails:{k}")
            cache.delete_sync(f"login_lock:{k}")
        access_token = create_access_token(data={"sub": canonical_username})
        refresh_token = create_refresh_token(data={"sub": canonical_username})

        # Set HttpOnly Cookies with max_age derived directly from each JWT's expiry
        response.set_cookie(
            key="access_token",
            value=access_token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=COOKIE_SAMESITE,
            max_age=get_token_max_age(access_token, ACCESS_TOKEN_EXPIRE_SECONDS),
            path="/",
        )
        response.set_cookie(
            key="refresh_token",
            value=refresh_token,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=COOKIE_SAMESITE,
            max_age=get_token_max_age(refresh_token, REFRESH_TOKEN_EXPIRE_SECONDS),
            path="/",
        )

        return {"message": "Login successful", "username": canonical_username}

    logger.warning("Auth login failed (%s)", redacted_actor)
    # Track failed attempts & enforce per-account exponential backoff via Redis
    max_attempts = 0
    for acct_key in account_keys:
        fail_key = f"login_fails:{acct_key}"
        attempts = (cache.get_sync(fail_key) or 0) + 1
        cache.set_sync(fail_key, attempts, ttl=3600)
        max_attempts = max(max_attempts, attempts)

    if max_attempts >= LOGIN_BACKOFF_THRESHOLD:
        exponent = min(6, max_attempts - LOGIN_BACKOFF_THRESHOLD)
        delay = min(LOGIN_BACKOFF_MAX_SECONDS, LOGIN_BACKOFF_BASE_SECONDS * (2 ** exponent))
        lock_payload = {"locked_until": _time.time() + delay}
        for acct_key in account_keys:
            cache.set_sync(f"login_lock:{acct_key}", lock_payload, ttl=delay)
        sentry_sdk.capture_message(
            f"Security Alert: Repeated failed login attempts ({redacted_actor} backoff={delay}s)",
            level="warning"
        )

    raise HTTPException(status_code=401, detail="Invalid credentials")

@app.post("/api/auth/refresh")
@limiter.limit("20/minute")
def refresh_token(request: Request, response: Response):
    token = request.cookies.get("refresh_token")
    if not token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    try:
        secret = get_signing_secret()
    except ValueError as cfg_err:
        raise HTTPException(status_code=500, detail="Server authentication configuration invalid") from cfg_err

    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"require": ["exp", "sub", "type", "jti"]},
        )
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    username = payload.get("sub")
    token_type = payload.get("type")
    jti = payload.get("jti")
    if not username or token_type != "refresh" or not isinstance(jti, str) or not jti.strip():
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    # Fail closed on Redis revocation store outage (503 instead of 401 or failing open)
    try:
        if is_token_revoked(cache, token, payload):
            raise HTTPException(status_code=401, detail="Token has been revoked")
    except CacheUnavailableError as cache_err:
        sentry_sdk.capture_exception(cache_err)
        raise HTTPException(status_code=503, detail="Authentication session store temporarily unavailable") from cache_err

    # Verify user still exists in PostgreSQL (503 on DB outage, 401 only if user missing)
    try:
        with db.get_db() as session:
            db_user = session.query(db.User).filter(func.lower(db.User.username) == func.lower(username)).first()
            if not db_user:
                raise HTTPException(status_code=401, detail="Session invalid: User record not found")
            canonical_username = db_user.username
    except HTTPException:
        raise
    except SQLAlchemyError as db_err:
        sentry_sdk.capture_exception(db_err)
        raise HTTPException(status_code=503, detail="Authentication database temporarily unavailable") from db_err

    # Rotate refresh token with single-use atomic jti consumption
    try:
        if not consume_refresh_token(cache, token, payload):
            raise HTTPException(status_code=401, detail="Token has been revoked")
    except CacheUnavailableError as cache_err:
        sentry_sdk.capture_exception(cache_err)
        raise HTTPException(status_code=503, detail="Authentication session store temporarily unavailable") from cache_err

    access_token = create_access_token(data={"sub": canonical_username})
    next_refresh = create_refresh_token(data={"sub": canonical_username})
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        max_age=get_token_max_age(access_token, ACCESS_TOKEN_EXPIRE_SECONDS),
        path="/",
    )
    response.set_cookie(
        key="refresh_token",
        value=next_refresh,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        max_age=get_token_max_age(next_refresh, REFRESH_TOKEN_EXPIRE_SECONDS),
        path="/",
    )

    return {"message": "Token refreshed successfully", "username": canonical_username}

def _extract_access_token(request: Request) -> Optional[str]:
    token = request.cookies.get("access_token")
    if token:
        return token
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1]
    return None


def _revoke_session_tokens(request: Request, response: Response) -> None:
    refresh_tok = request.cookies.get("refresh_token")
    if refresh_tok:
        try:
            revoke_token(cache, refresh_tok, default_ttl=REFRESH_TOKEN_EXPIRE_SECONDS, reason="revoked")
        except Exception as exc:
            logger.warning("Failed to revoke refresh token: %s", type(exc).__name__)

    access_tok = _extract_access_token(request)
    if access_tok:
        try:
            revoke_token(cache, access_tok, default_ttl=ACCESS_TOKEN_EXPIRE_SECONDS, reason="revoked")
        except Exception as exc:
            logger.warning("Failed to revoke access token: %s", type(exc).__name__)

    response.delete_cookie(key="access_token", path="/", httponly=True, secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE)
    response.delete_cookie(key="refresh_token", path="/", httponly=True, secure=COOKIE_SECURE, samesite=COOKIE_SAMESITE)


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    _revoke_session_tokens(request, response)
    return {"message": "Logged out securely"}


@app.post("/api/auth/change-password")
@limiter.limit("5/minute", key_func=_rate_limit_by_user_or_ip)
def change_password(
    data: ChangePasswordRequest,
    request: Request,
    current_user: str = Depends(get_current_user),
):
    if not data.current_password:
        raise HTTPException(status_code=400, detail="Current password is required.")
    if not data.new_password or len(data.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters long.")
    if len(data.new_password.encode("utf-8")) > 72:
        raise HTTPException(status_code=400, detail="New password must be at most 72 bytes in UTF-8.")
    if data.new_password == data.current_password:
        raise HTTPException(status_code=400, detail="New password must differ from current password.")

    from core.security import hash_password

    with db.get_db() as session:
        db_user = (
            session.query(db.User)
            .filter(func.lower(db.User.username) == func.lower(current_user))
            .first()
        )
        if not db_user:
            raise HTTPException(status_code=404, detail="User not found.")
        valid, _ = verify_password(data.current_password, db_user.password)
        if not valid:
            raise HTTPException(status_code=400, detail="Current password is incorrect.")
        db_user.password = hash_password(data.new_password)
        session.commit()

    logger.info("Password changed (%s)", redact_identifier(current_user))
    return {"message": "Password updated successfully"}

# --- User Profile ---
class ThemeUpdate(BaseModel):
    username: str
    theme_url: Optional[str] = None

def verify_owner(current_user: str, target_user: str):
    if not current_user or not target_user or current_user != target_user:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operation not permitted: You do not own this data sector."
        )


@app.get("/api/user/theme")
def get_theme(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    theme = db.get_user_theme(username)
    return {"theme_url": theme}

@app.get("/api/profile/{username}")
@limiter.limit("60/minute")
def get_profile(username: str, request: Request, viewer: Optional[str] = Depends(get_optional_current_user)):
    profile = db.get_public_profile(username, viewer_username=viewer)
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    return profile


@app.get("/api/community/feed")
@limiter.limit("30/minute")
def get_community_feed(request: Request, limit: int = Query(default=30, ge=1, le=50)):
    with db.get_db() as session:
        rows = (
            session.query(db.WatchHistory, db.User, db.Anime)
            .join(db.User, func.lower(db.WatchHistory.username) == func.lower(db.User.username))
            .join(db.Anime, db.WatchHistory.anime_id == db.Anime.id)
            .filter(db.User.is_public.is_(True), db.User.list_is_public.is_(True))
            .order_by(db.WatchHistory.timestamp.desc())
            .limit(limit)
            .all()
        )
        items = []
        for wh, usr, anime in rows:
            target_id = anime.anilist_id or anime.mal_id
            items.append({
                "username": usr.username,
                "action": f"Watched Episode {wh.episode_num}" if wh.episode_num is not None else "Updated progress",
                "anime_title": anime.title_english or anime.title_romaji or "Unknown Title",
                "anime_id": target_id,
                "timestamp": wh.timestamp.isoformat() if wh.timestamp else None,
            })
        return {"data": items}


import urllib.parse

DEFAULT_ALLOWED_IMAGE_HOSTS = {
    "s4.anilist.co",
    "cdn.myanimelist.net",
    "media.kitsu.io",
    "images.weserv.nl",
}
_extra_hosts = {
    h.strip().lower()
    for h in os.getenv("ALLOWED_IMAGE_HOSTS", "").split(",")
    if h.strip()
}
ALLOWED_IMAGE_HOSTS = DEFAULT_ALLOWED_IMAGE_HOSTS | _extra_hosts
CSS_URL_UNSAFE_RE = re.compile(r"[\s()'\"\\<>;{}`\x00-\x1f\x7f]")
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def validate_profile_image_url(url: Optional[str], owner_username: str) -> Optional[str]:
    """Allow only caller-owned /uploads/<file> URLs or allowlisted HTTPS image URLs."""
    if url is None:
        return None
    clean = url.strip()
    if clean == "":
        return ""
    if len(clean) > 2048 or CSS_URL_UNSAFE_RE.search(clean):
        raise HTTPException(status_code=400, detail="Invalid characters in image URL.")

    if clean.startswith("/uploads/"):
        filename = clean[len("/uploads/"):]
        if not db.is_upload_owned_by(filename, owner_username):
            raise HTTPException(status_code=403, detail="Upload not found or not owned by user.")
        return f"/uploads/{filename}"

    parsed = urllib.parse.urlparse(clean)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.hostname.lower() not in ALLOWED_IMAGE_HOSTS
    ):
        raise HTTPException(
            status_code=400,
            detail="Image URL must be your own upload or an allowlisted HTTPS image URL.",
        )
    return clean


def validate_theme_color(color: Optional[str]) -> Optional[str]:
    if color is None:
        return None
    clean = color.strip()
    if clean == "":
        return ""
    if not HEX_COLOR_RE.fullmatch(clean):
        raise HTTPException(status_code=400, detail="theme_color must be a valid hex color (#RGB or #RRGGBB).")
    return clean


@app.post("/api/user/theme")
def update_theme(data: ThemeUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    safe_url = validate_profile_image_url(data.theme_url, current_user)
    db.set_user_theme(current_user, safe_url)
    return {"message": "Theme updated"}

class DiscoverMode(str, Enum):
    search = "search"
    top = "top"
    trending = "trending"


class SeasonEnum(str, Enum):
    WINTER = "WINTER"
    SPRING = "SPRING"
    SUMMER = "SUMMER"
    FALL = "FALL"


CANONICAL_COLLECTION_STATUS_MAP = {
    "watching": "Watching",
    "completed": "Completed",
    "plan to watch": "Plan to Watch",
    "plan_to_watch": "Plan to Watch",
    "dropped": "Dropped",
    "on hold": "On Hold",
    "on_hold": "On Hold",
    "paused": "On Hold",
}


def _normalize_collection_status(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    clean = value.strip()
    mapped = CANONICAL_COLLECTION_STATUS_MAP.get(clean.lower())
    if not mapped:
        allowed = ", ".join(["Watching", "Completed", "Plan to Watch", "On Hold", "Dropped"])
        raise ValueError(f"Invalid status '{value}'. Allowed values: {allowed}")
    return mapped


# --- Anime APIs ---
@app.get("/api/anime/discover")
@limiter.limit("30/minute")
async def discover_anime(
    request: Request,
    mode: DiscoverMode = DiscoverMode.search,
    query: Optional[str] = Query(default=None, max_length=200),
    genre: Optional[str] = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1, le=500),
    perPage: Optional[int] = Query(default=None, ge=1, le=50),
    per_page: Optional[int] = Query(default=None, ge=1, le=50),
):
    # Standardize pagination parameters
    final_per_page = perPage or per_page or 50
    # Map 'top' mode (from Trending tab) to the correct AniList mode
    effective_mode = "top" if mode in (DiscoverMode.top, DiscoverMode.trending) else mode.value

    genres = [genre] if genre else None
    data, page_info = await al.fetch_anilist(query=query, mode=effective_mode, genres=genres, page=page, perPage=final_per_page)
    return {"data": data, "pageInfo": page_info}

from utils.schedule_utils import ScheduleFetchError, UpstreamProviderError


@app.exception_handler(UpstreamProviderError)
async def upstream_provider_exception_handler(request: Request, exc: UpstreamProviderError):
    request_id = _get_or_create_request_id(request)
    logger.warning(
        "Upstream provider unavailable (request_id=%s provider=%s): %s",
        request_id,
        getattr(exc, "provider", None),
        exc,
    )
    sentry_sdk.capture_exception(exc)
    msg = "Upstream anime data providers are temporarily unavailable. Please try again shortly."
    return JSONResponse(
        status_code=503,
        content={
            "error": "upstream_unavailable",
            "detail": msg,
            "message": msg,
            "request_id": request_id,
        },
        headers={"X-Request-Id": request_id},
    )

@app.get("/api/anime/schedule")
@limiter.limit("30/minute")
async def get_schedule(day: str, request: Request, timezone: str = "UTC"):
    try:
        data = await al.fetch_airing_schedule(day, timezone)
        return JSONResponse(status_code=200, content={
            "data": data,
            "meta": {
                "day": day,
                "timezone": timezone,
                "source": data[0]["source"] if data else "unknown",
                "cached": True
            }
        })
    except ScheduleFetchError as e:
        request_id = _get_or_create_request_id(request)
        logger.warning("Schedule unavailable (request_id=%s): %s", request_id, e)
        sentry_sdk.capture_exception(e)
        return JSONResponse(
            status_code=503,
            content={"error": "schedule_unavailable", "message": "Schedule service temporarily unavailable.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )
    except ValueError as e:
        request_id = _get_or_create_request_id(request)
        logger.info("Invalid schedule params (request_id=%s): %s", request_id, e)
        return JSONResponse(
            status_code=422,
            content={"error": "invalid_params", "message": "Invalid schedule day or timezone parameter.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )
    except Exception as e:
        request_id = _get_or_create_request_id(request)
        logger.exception("Schedule endpoint failed (request_id=%s): %s", request_id, e)
        sentry_sdk.capture_exception(e)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": "An internal server error occurred.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )

def _fetch_user_genre_weights_sync(username: str):
    with db.get_db() as session:
        user_record = session.query(db.User).filter(db.User.username == username).first()
        return user_record.genre_weights if user_record else None


def _fetch_user_anime_ids_sync(username: str) -> set[int]:
    user_anime_ids = set()
    with db.get_db() as session:
        ids = session.execute(text('''
            SELECT a.anilist_id, a.mal_id
            FROM anime a
            JOIN user_anime_list ual ON a.id = ual.anime_id
            WHERE LOWER(ual.user_id) = LOWER(:user)
        '''), {"user": username}).fetchall()
        for anilist_id, mal_id in ids:
            if anilist_id:
                user_anime_ids.add(anilist_id)
            if mal_id:
                user_anime_ids.add(mal_id)
    return user_anime_ids


@app.get("/api/anime/recommendations")
@limiter.limit("20/minute", key_func=_rate_limit_by_user_or_ip)
async def get_recommendations(
    username: str,
    request: Request,
    genre: Optional[str] = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1, le=500),
    perPage: int = Query(default=50, ge=1, le=50),
    current_user: str = Depends(get_current_user),
):
    verify_owner(current_user, username)
    if genre == "": genre = None

    # 1. Hot Cache lookup — O(1) memory read (pre-computed by worker on every write)
    cache_key = f"user:{username}:genre_weights"
    genre_weights = await cache.get(cache_key)

    # 2. Postgres source-of-truth fallback (offloaded to threadpool)
    if not genre_weights:
        genre_weights = await asyncio.to_thread(_fetch_user_genre_weights_sync, username)
        if genre_weights:
            await cache.set(cache_key, genre_weights, ttl=86400)  # Re-warm cache

    # 3. Cold-start short-circuit — new user with no collection signal yet
    if not genre_weights:
        data, page_info = await al.fetch_anilist(mode="trending", perPage=perPage, page=page, genres=[genre] if genre else None)
        pag = page_info or {
            "total": len(data),
            "lastPage": page if data else 0,
            "hasNextPage": False,
        }
        return {"data": data, "pageInfo": pag}

    # 4. Optimised 2-column collection filter — offloaded to threadpool
    user_anime_ids = await asyncio.to_thread(_fetch_user_anime_ids_sync, username)

    def _is_in_collection(item: dict) -> bool:
        al_id = item.get("idAniList")
        mal_id = item.get("idMal")
        fallback_id = item.get("mal_id")
        return (
            (al_id is not None and al_id in user_anime_ids)
            or (mal_id is not None and mal_id in user_anime_ids)
            or (fallback_id is not None and fallback_id in user_anime_ids)
        )

    # ENDLESS_HORIZON Protocol: If we need more than the first 150 candidates,
    # we switch to a stream-based discovery while still filtering for collection duplicates.
    is_beyond_pool = (page * perPage) > 150

    if is_beyond_pool:
        stream_candidates, stream_page_info = await al.fetch_anilist(
            mode="top", perPage=perPage, page=page, genres=[genre] if genre else None
        )
        filtered_stream = [a for a in stream_candidates if not _is_in_collection(a)]
        stream_pag = stream_page_info or {}
        has_next = bool(stream_pag.get("hasNextPage", False)) and len(stream_candidates) > 0
        raw_total = stream_pag.get("total")
        total = int(raw_total) if raw_total is not None else len(filtered_stream)
        raw_last = stream_pag.get("lastPage")
        last_page = int(raw_last) if raw_last is not None else (page if filtered_stream else 0)
        return {
            "data": filtered_stream,
            "pageInfo": {
                "total": total,
                "lastPage": last_page,
                "hasNextPage": has_next,
            },
        }

    # Build up to a 150-item candidate pool using multiple 50-item AniList pages
    candidates = []
    seen_candidate_keys = set()
    stream_has_more_pages = False
    upstream_total = None
    upstream_last_page = None
    for pool_page in (1, 2, 3):
        batch, batch_page_info = await al.fetch_anilist(
            mode="top",
            perPage=50,
            page=pool_page,
            genres=[genre] if genre else None,
        )
        if batch_page_info:
            if batch_page_info.get("total") is not None:
                upstream_total = batch_page_info.get("total")
            if batch_page_info.get("lastPage") is not None:
                upstream_last_page = batch_page_info.get("lastPage")
            stream_has_more_pages = bool(batch_page_info.get("hasNextPage", False))
        else:
            stream_has_more_pages = False

        for item in batch or []:
            item_key = item.get("aid") or item.get("idAniList") or item.get("mal_id")
            if item_key is None or item_key not in seen_candidate_keys:
                if item_key is not None:
                    seen_candidate_keys.add(item_key)
                candidates.append(item)

        if not batch or not stream_has_more_pages:
            break

    scored_candidates = []
    for anime in candidates:
        if genre and genre not in [g['name'] for g in anime.get('genres', [])]:
            continue
        if _is_in_collection(anime):
            continue

        # 1. Sequel Awareness (skip sequels whose ANIME prequel is not in the user's collection)
        is_sequel_missing_prequel = False
        for rel in anime.get('relations', []) or []:
            if rel.get('relationType') == 'PREQUEL':
                node = rel.get('node') or {}
                if node.get('type') and node.get('type') != 'ANIME':
                    continue
                pre_id = node.get('id')
                pre_id_mal = node.get('idMal')
                in_collection = (
                    (pre_id is not None and pre_id in user_anime_ids)
                    or (pre_id_mal is not None and pre_id_mal in user_anime_ids)
                )
                if (pre_id is not None or pre_id_mal is not None) and not in_collection:
                    is_sequel_missing_prequel = True
                    break

        if is_sequel_missing_prequel:
            continue

        # 2. Content Scoring
        score = 0
        for g in anime.get('genres', []):
            score += genre_weights.get(g['name'], 0)
        for tag in anime.get('tags', []):
            score += (genre_weights.get(tag, 0) * 0.5)

        score += (anime.get('score', 0) / 10.0)
        anime['_match_score'] = score
        scored_candidates.append(anime)

    # Compute local pagination from actual scored results
    scored_candidates.sort(key=lambda x: x.get('_match_score', 0), reverse=True)
    start = (page - 1) * perPage
    end = start + perPage
    page_items = scored_candidates[start:end]

    pool_total = len(scored_candidates)
    pool_last_page = math.ceil(pool_total / perPage) if pool_total > 0 else 0
    has_more_in_pool = end < pool_total
    has_beyond_pool = stream_has_more_pages and (page * perPage >= 150) and len(page_items) > 0

    if has_beyond_pool:
        reported_total = max(pool_total, int(upstream_total or pool_total))
        reported_last_page = max(pool_last_page, int(upstream_last_page or (page + 1)))
        has_next = True
    else:
        reported_total = pool_total
        reported_last_page = pool_last_page
        has_next = has_more_in_pool

    return {
        "data": page_items,
        "pageInfo": {
            "total": reported_total,
            "lastPage": reported_last_page,
            "hasNextPage": has_next,
        },
    }

# --- Collection ---
class AnimeSave(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    anime_id: Optional[Union[int, str]] = None
    idMal: Optional[int] = Field(default=None, ge=1)
    status: Optional[str] = None
    score: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)
    # Legacy optional client fields (ignored when writing shared catalog metadata)
    title: Optional[str] = Field(default=None, max_length=500)
    image_url: Optional[str] = Field(default=None, max_length=2048)
    episodes: Optional[int] = Field(default=None, ge=0, le=50000)
    genres: Optional[str] = Field(default=None, max_length=1000)
    coop_friend_username: Optional[str] = Field(default=None, max_length=64)
    drop_reason: Optional[str] = Field(default=None, max_length=500)

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_collection_status(v)


def _parse_namespaced_ids(
    anime_id: Optional[Union[int, str]] = None,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> tuple[Optional[int], Optional[int]]:
    resolved_anilist = anilist_id
    resolved_mal = mal_id
    if isinstance(anime_id, str):
        if anime_id.startswith("anilist_") and resolved_anilist is None:
            raw = anime_id.split("_", 1)[1]
            if raw.isdigit():
                resolved_anilist = int(raw)
        elif anime_id.startswith("mal_") and resolved_mal is None:
            raw = anime_id.split("_", 1)[1]
            if raw.isdigit():
                resolved_mal = int(raw)
    return resolved_anilist, resolved_mal


def _has_complete_local_catalog_sync(
    anilist_id: Optional[int],
    mal_id: Optional[int],
) -> bool:
    with db.get_db() as session:
        existing = db._find_anime_by_ids(session, anilist_id=anilist_id, mal_id=mal_id)
        return bool(
            existing
            and existing.title_romaji
            and existing.image_url
            and existing.episodes is not None
            and existing.season_year is not None
            and existing.genres
        )


async def _resolve_server_catalog_metadata(
    anilist_id: Optional[int],
    mal_id: Optional[int],
) -> Optional[dict]:
    """Fetch authoritative catalog metadata from AniList/Jikan server-side."""
    if await asyncio.to_thread(_has_complete_local_catalog_sync, anilist_id, mal_id):
        return None

    media = None
    try:
        if anilist_id is not None:
            media = await al.fetch_anilist_media(anilist_id, is_mal=False)
        elif mal_id is not None:
            media = await al.fetch_anilist_media(mal_id, is_mal=True)
    except Exception as exc:
        logger.warning("AniList catalog lookup failed (anilist_id=%s mal_id=%s): %s", anilist_id, mal_id, exc)

    if media:
        if anilist_id is not None and media.get("idAniList") is not None and media.get("idAniList") != anilist_id:
            return None
        if mal_id is not None and media.get("idMal") is not None and media.get("idMal") != mal_id:
            media = dict(media)
            media["idMal"] = mal_id
        return media

    if mal_id is not None:
        try:
            jikan_res = await MetadataEngine().fetch_jikan_media(mal_id)
            j_data = (jikan_res or {}).get("data")
            if j_data:
                return {
                    "idMal": mal_id,
                    "idAniList": None,
                    "title_english": j_data.get("title_english"),
                    "title_romaji": j_data.get("title"),
                    "title_native": j_data.get("title_japanese"),
                    "images": j_data.get("images") or {},
                    "episodes": j_data.get("episodes"),
                    "year": j_data.get("year"),
                    "type": j_data.get("type"),
                    "status": j_data.get("status"),
                    "genres": [{"name": g.get("name")} for g in j_data.get("genres", []) if g.get("name")],
                }
        except Exception as exc:
            logger.warning("Jikan catalog fallback failed (mal_id=%s): %s", mal_id, exc)

    return None


# SEC-002: Protected in turn 10
@app.get("/api/collection")
def get_collection(username: str, status_filter: str = "All", current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    items = db.get_user_anime(username, status_filter)
    # Map tuple to dict for easy JSON parsing
    result = []
    for item in items:
        result.append({
            "username":              item.username,
            "anime_id":              item.anime_id,
            "anilist_id":            item.anilist_id,
            "mal_id":                item.idMal,
            "title":                 item.title,
            "image_url":             upscale_image_url(item.image_url),
            "status":                item.status,
            "score":                 item.score,
            "episodes":              item.episodes,
            "genres":                item.genres,
            "review":                item.review,
            "progress":              item.progress,
            "seasons_json":          item.seasons_json,
            "coop_friend_username":  item.coop_friend_username,
            "drop_reason":           item.drop_reason,
            "idMal":                 item.idMal,
            "custom_tags":           item.custom_tags,
            "private_notes":         item.private_notes,
            "score_story":           item.score_story,
            "score_art":             item.score_art,
            "score_sound":           item.score_sound,
            "series_name":           item.series_name,
            "season_year":           item.season_year,
        })
    return {"data": result}

@app.post("/api/collection")
async def save_collection(data: AnimeSave, request: Request, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(
        data.anime_id,
        anilist_id=data.anilist_id,
        mal_id=data.mal_id if data.mal_id is not None else data.idMal,
    )
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")

    catalog_data = None
    try:
        catalog_data = await asyncio.wait_for(
            _resolve_server_catalog_metadata(anilist_id, mal_id),
            timeout=5.0,
        )
    except Exception as cat_err:
        logger.warning("Catalog resolution skipped (anilist_id=%s mal_id=%s): %s", anilist_id, mal_id, cat_err)

    await asyncio.to_thread(
        db.save_anime_to_db,
        data.username,
        anilist_id=anilist_id,
        mal_id=mal_id,
        status=data.status,
        score=data.score,
        coop_friend_username=data.coop_friend_username,
        drop_reason=data.drop_reason,
        catalog_data=catalog_data,
    )
    try:
        from core.series_grouper import enrich_anime_series
        await asyncio.wait_for(
            enrich_anime_series(anilist_id=anilist_id, mal_id=mal_id),
            timeout=5.0,
        )
    except Exception as enrich_err:
        logger.warning("Series enrichment skipped (anilist_id=%s mal_id=%s): %s", anilist_id, mal_id, enrich_err)

    await enqueue_debounced_job(
        getattr(request.app.state, "arq_pool", None),
        "compute_user_genre_weights",
        data.username,
        job_id_prefix="compute_weights",
        defer_by=10,
    )
    return {"message": "Saved to collection"}

class ProgressUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anime_id: Optional[Union[int, str]] = None
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    seasons_json: Optional[str] = Field(default=None, max_length=20000)
    episode_progress: int = Field(default=0, ge=0, le=50000)

@app.post("/api/collection/progress")
def update_progress(data: ProgressUpdate, background_tasks: BackgroundTasks, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(data.anime_id, anilist_id=data.anilist_id, mal_id=data.mal_id)
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")

    with db.get_db() as session:
        anime_uuid = db.resolve_anime_uuid(session, data.anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            raise HTTPException(status_code=404, detail="Anime metadata not found")
        anime = session.query(db.Anime).filter(db.Anime.id == anime_uuid).first()
        if not anime:
            raise HTTPException(status_code=404, detail="Anime metadata not found")

        known_episodes = getattr(anime, "episodes", None)
        if isinstance(known_episodes, int) and known_episodes > 0 and data.episode_progress > known_episodes:
            raise HTTPException(
                status_code=422,
                detail=f"episode_progress ({data.episode_progress}) cannot exceed known episode count ({known_episodes}).",
            )

        # Update progress + optional seasons_json + status in one statement, requiring an existing list entry
        if "seasons_json" in data.model_fields_set and data.seasons_json is not None:
            upd_res = session.execute(
                text("""
                    UPDATE user_anime_list
                    SET seasons_json = :sj,
                        episodes_watched = :p,
                        status = CASE WHEN :p >= :e THEN 'Completed' ELSE status END
                    WHERE LOWER(user_id) = LOWER(:u) AND anime_id = :aid
                    RETURNING user_id
                """),
                {"sj": data.seasons_json, "p": data.episode_progress, "e": known_episodes or 9999, "u": data.username, "aid": anime.id},
            )
        else:
            upd_res = session.execute(
                text("""
                    UPDATE user_anime_list
                    SET episodes_watched = :p,
                        status = CASE WHEN :p >= :e THEN 'Completed' ELSE status END
                    WHERE LOWER(user_id) = LOWER(:u) AND anime_id = :aid
                    RETURNING user_id
                """),
                {"p": data.episode_progress, "e": known_episodes or 9999, "u": data.username, "aid": anime.id},
            )

        updated_row = upd_res.first() if upd_res is not None else None
        if not updated_row:
            raise HTTPException(status_code=404, detail="Anime not found in user's collection")
        canonical_username = updated_row[0] if isinstance(updated_row[0], str) else current_user

        # Log to watch_history in the same atomic transaction
        session.execute(
            text("INSERT INTO watch_history (username, anime_id, episode_num) VALUES (:u, :aid, :e)"),
            {"u": canonical_username, "aid": anime.id, "e": data.episode_progress}
        )
        session.commit()

    return {"message": "Progress synchronized"}


class ReviewUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anime_id: Optional[Union[int, str]] = None
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    review: str = Field(..., max_length=10000)

@app.post("/api/collection/review")
def update_review(data: ReviewUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(data.anime_id, anilist_id=data.anilist_id, mal_id=data.mal_id)
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")
    raw_review = data.review if data.review is not None else ""
    if not db.update_review(data.username, data.anime_id, raw_review, anilist_id=anilist_id, mal_id=mal_id):
        raise HTTPException(status_code=404, detail="Anime not found in master records.")
    return {"message": "Review updated"}

class ScoreUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anime_id: Optional[Union[int, str]] = None
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    score: float = Field(..., ge=0.0, le=10.0, allow_inf_nan=False)

@app.post("/api/collection/score")
def update_score(data: ScoreUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(data.anime_id, anilist_id=data.anilist_id, mal_id=data.mal_id)
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")
    with db.get_db() as conn:
        anime_uuid = db.resolve_anime_uuid(conn, data.anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            raise HTTPException(status_code=404, detail="Anime not found in master records.")
        
        conn.execute(
            text("""
                UPDATE user_anime_list 
                SET score = :score 
                WHERE LOWER(user_id) = LOWER(:uid) AND anime_id = :aid
            """),
            {"score": data.score, "uid": data.username, "aid": anime_uuid}
        )
        conn.commit()
    return {"message": "Score updated"}

@app.delete("/api/collection")
async def delete_collection(
    username: str,
    request: Request,
    anime_id: Optional[str] = None,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
    current_user: str = Depends(get_current_user),
):
    verify_owner(current_user, username)
    resolved_anilist, resolved_mal = _parse_namespaced_ids(anime_id, anilist_id=anilist_id, mal_id=mal_id)
    if resolved_anilist is None and resolved_mal is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")
    await asyncio.to_thread(
        db.delete_anime_from_db,
        username,
        anime_id,
        anilist_id=resolved_anilist,
        mal_id=resolved_mal,
    )
    await enqueue_debounced_job(
        getattr(request.app.state, "arq_pool", None),
        "compute_user_genre_weights",
        username,
        job_id_prefix="compute_weights",
        defer_by=10,
    )
    return {"message": "Deleted from collection"}

class SeriesNameUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anime_id: Optional[Union[int, str]] = None
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    series_name: Optional[str] = Field(default=None, max_length=255)

@app.post("/api/collection/series")
def update_series_name(data: SeriesNameUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(data.anime_id, anilist_id=data.anilist_id, mal_id=data.mal_id)
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")
    if not db.set_series_name(data.username, data.anime_id, data.series_name, anilist_id=anilist_id, mal_id=mal_id):
        raise HTTPException(status_code=404, detail="Anime not found in master records.")
    return {"message": "Series name updated"}

# --- Advanced Features APIs ---
import requests
import random
from datetime import datetime, timedelta, timezone

@app.get("/api/user/stats/{username}")
def get_user_stats(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    
    with db.get_db() as conn:
        # Aggregate episodes and mean score natively in Postgres (O(1))
        # NULLIF(score, 0) ensures unscored entries (0) are ignored in the AVG calculation.
        stats_row = conn.execute(
            text('''
                SELECT 
                    COUNT(*), 
                    COALESCE(SUM(episodes_watched), 0), 
                    COALESCE(AVG(NULLIF(score, 0)), 0.0) 
                FROM user_anime_list 
                WHERE LOWER(user_id) = LOWER(:u)
            '''), 
            {'u': username}
        ).first()
        
        total_anime = stats_row[0] or 0
        total_episodes = stats_row[1] or 0
        mean_score = float(stats_row[2]) or 0.0

        # Lightweight genre projection (drastically cuts memory vs full ORM load)
        genre_rows = conn.execute(
            text('''
                SELECT a.genres 
                FROM anime a 
                JOIN user_anime_list ual ON a.id = ual.anime_id 
                WHERE LOWER(ual.user_id) = LOWER(:u)
            '''), 
            {'u': username}
        ).fetchall()

    genre_counts = {}
    
    for row in genre_rows:
        genres_val = row[0]
        if not genres_val:
            continue
            
        try:
            # Handle legacy string format "Action, Adventure" vs new JSON `[{"name": "Action"}]`
            if isinstance(genres_val, list):
                for g in genres_val:
                    if isinstance(g, dict) and 'name' in g:
                        name = g['name'].strip().title()
                        genre_counts[name] = genre_counts.get(name, 0) + 1
            elif isinstance(genres_val, str):
                for g in [x.strip().title() for x in genres_val.split(',') if x.strip()]:
                    genre_counts[g] = genre_counts.get(g, 0) + 1
        except Exception:
            # Skip corrupted legacy rows silently
            pass
            
    return {
        "total_anime": total_anime,
        "total_episodes": total_episodes,
        "mean_score": round(mean_score, 2),
        "genre_counts": genre_counts
    }

@app.delete("/api/collection/purge")
def purge_all_data(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    db.purge_user_data(username)
    return {"message": "PURGE_COMPLETE // ALL DATA WIPED"}

@app.get("/api/collection/backlog")
def get_backlog(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    
    with db.get_db() as conn:
        # 1. Total Unwatched Episodes (COALESCE to 0 if list is empty)
        total_eps = conn.execute(
            text('''
                SELECT COALESCE(SUM(a.episodes), 0)
                FROM anime a
                JOIN user_anime_list ual ON a.id = ual.anime_id
                WHERE LOWER(ual.user_id) = LOWER(:u) AND ual.status = 'Plan to Watch'
            '''),
            {'u': username}
        ).scalar() or 0
        
        # 2. Recent Watch History (30 Days)
        thirty_days_ago = datetime.now() - timedelta(days=30)
        recent_count = conn.execute(
            text('SELECT count(*) FROM watch_history WHERE LOWER(username) = LOWER(:u) AND timestamp > :cutoff'), 
            {'u': username, 'cutoff': thirty_days_ago}
        ).scalar() or 0
        
        # 3. Random Roulette Pick (Fast per-user table scan)
        roulette_row = conn.execute(
            text('''
                SELECT a.anilist_id, a.mal_id, a.title_romaji, a.image_url, a.episodes, a.genres
                FROM anime a
                JOIN user_anime_list ual ON a.id = ual.anime_id
                WHERE LOWER(ual.user_id) = LOWER(:u) AND ual.status = 'Plan to Watch'
                ORDER BY RANDOM() LIMIT 1
            '''),
            {'u': username}
        ).first()

    eps_per_week = max((recent_count / 4.2), 5.0) # 4.2 weeks in a month
    weeks_to_clear = total_eps / eps_per_week
    
    roulette = None
    if roulette_row:
        roulette = {
            "anime_id":  roulette_row.anilist_id or roulette_row.mal_id,
            "title":     roulette_row.title_romaji,
            "image_url": roulette_row.image_url,
            "episodes":  roulette_row.episodes,
            # Handle legacy string/JSON format to ensure frontend gets a clean string
            "genres":    ", ".join([g.get('name', '') for g in roulette_row.genres]) if isinstance(roulette_row.genres, list) else roulette_row.genres
        }
        
    return {
        "total_unwatched_episodes": total_eps,
        "estimated_weeks_to_clear": round(weeks_to_clear, 1),
        "roulette_pick": roulette
    }

@app.get("/api/collection/export")
@limiter.limit("10/minute", key_func=_rate_limit_by_user_or_ip)
def export_collection(username: str, request: Request, current_user: str = Depends(get_current_user)):
    # SEC-002: Verify ownership before allowing export (IDOR Protection)
    verify_owner(current_user, username)
    items = db.get_user_anime(username, "All")
    # Tuple index map (from database.get_user_anime):
    # 0=username, 1=anime_id, 2=title, 3=image_url, 4=status, 5=score,
    # 6=episodes, 7=genres, 8=review, 9=progress, 10=seasons_json,
    # 11=coop_friend_username, 12=drop_reason, 13=idMal,
    # 14=custom_tags, 15=private_notes, 16=score_story,
    # 17=score_art, 18=score_sound, 19=series_name
    export_data = []
    for item in items:
        export_data.append({
            "anime_id":             item.anime_id,
            "anilist_id":           item.anilist_id,
            "mal_id":               item.idMal,
            "title":                item.title,
            "image_url":            item.image_url,
            "status":               item.status,
            "score":                item.score,
            "episodes":             item.episodes,
            "genres":               item.genres,
            "review":               item.review,
            "progress":             item.progress,
            "seasons_json":         item.seasons_json,
            "coop_friend_username": item.coop_friend_username,
            "drop_reason":          item.drop_reason,
            "custom_tags":          item.custom_tags,
            "private_notes":        item.private_notes,
            "score_story":          item.score_story,
            "score_art":            item.score_art,
            "score_sound":          item.score_sound,
            "series_name":          item.series_name,
        })
    return export_data


@app.get("/api/anime/details/{media_id}")
@limiter.limit("30/minute")
async def get_anime_details(media_id: int, request: Request):
    return await MetadataEngine().resolve_anime_details(media_id)


# --- Backlog & Preferences ---
class StatusUpdate(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        mapped = _normalize_collection_status(v)
        if not mapped:
            raise ValueError("status is required")
        return mapped


ALLOWED_THEME_SELECTIONS = {
    "NEURAL_DARK",
    "CRYOGENIC",
    "SPECTRAL",
    "EUPHORIC",
    "OVERRIDE",
    "HAZARD",
    "Dark",
    "Winter",
    "Halloween",
    "White",
    "Custom",
    "Personal",
}


class PreferencesUpdate(BaseModel):
    watch_rate_per_day: Optional[int] = Field(default=None, ge=1, le=50)
    theme: Optional[str] = Field(default=None, min_length=1, max_length=32)

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        clean = v.strip()
        if clean not in ALLOWED_THEME_SELECTIONS:
            raise ValueError(f"Unsupported theme '{v}'")
        return clean

@app.get("/api/anime/list")
def get_anime_list(status: str, username: str = Depends(get_current_user)):
    status_map = {
        "PLAN_TO_WATCH": "Plan to Watch",
        "WATCHING": "Watching",
        "COMPLETED": "Completed",
        "DROPPED": "Dropped",
        "PAUSED": "On Hold"
    }
    db_status = status_map.get(status, status)

    with db.get_db() as session:
        # Phase 6: fetch user's title preference (default 'english')
        user_obj = session.query(db.User).filter(func.lower(db.User.username) == func.lower(username)).first()
        pref = (user_obj.title_preference if user_obj else None) or "english"

        results = session.query(db.UserAnimeList, db.Anime)\
            .join(db.Anime, db.UserAnimeList.anime_id == db.Anime.id)\
            .filter(func.lower(db.UserAnimeList.user_id) == func.lower(username))\
            .filter(db.UserAnimeList.status == db_status)\
            .all()

        from utils.title_utils import get_display_title
        return [
            {
                # Phase 3: namespaced key — never mix raw integers from different ID spaces
                "id": f"anilist_{a.anilist_id}" if a.anilist_id else f"mal_{a.mal_id}",
                "mal_id": a.mal_id,
                "title": a.title_romaji,
                # Phase 6: computed display title honouring user preference
                "display_title": get_display_title(
                    getattr(a, 'title_english', None),
                    getattr(a, 'title_romaji', None),
                    getattr(a, 'title_native', None),
                    pref,
                ),
                "episodes": a.episodes or 0,
                "watched_episodes": ul.episodes_watched or 0,
                "format": a.format or "TV",
                "genres": [g.get('name') for g in a.genres] if a.genres and isinstance(a.genres, list) else [],
                "cover_image": a.image_url,
                "score": ul.score,
                "rank": a.popularity or 0
            }
            for ul, a in results
        ]

@app.patch("/api/anime/{id}/status")
def update_status(id: str, data: StatusUpdate, username: str = Depends(get_current_user)):
    status_map = {
        "PLAN_TO_WATCH": "Plan to Watch",
        "WATCHING": "Watching",
        "COMPLETED": "Completed",
        "DROPPED": "Dropped",
        "PAUSED": "On Hold"
    }
    db_status = status_map.get(data.status, data.status)
    
    with db.get_db() as session:
        anime_uuid = db.resolve_anime_uuid(session, id)
        if not anime_uuid:
            raise HTTPException(status_code=404, detail="Anime not found")
            
        ul_entry = session.query(db.UserAnimeList).filter(
            func.lower(db.UserAnimeList.user_id) == func.lower(username),
            db.UserAnimeList.anime_id == anime_uuid
        ).first()
        
        if not ul_entry:
            # If not in collection, we could add it, but for now we expect it to be there
            raise HTTPException(status_code=404, detail="Anime not in collection")
            
        ul_entry.status = db_status
        session.commit()
        
        # Sentry log
        sentry_sdk.capture_message("backlog.status_updated", level="info",
            extras={"anime_id": id, "new_status": data.status, "user_id": username})
            
        # Return the updated entry (refetching to get full anime data)
        updated = session.query(db.UserAnimeList, db.Anime)\
            .join(db.Anime, db.UserAnimeList.anime_id == db.Anime.id)\
            .filter(db.UserAnimeList.id == ul_entry.id).first()
            
        ul, a = updated
        return {
            # Phase 3: namespaced key
            "id": f"anilist_{a.anilist_id}" if a.anilist_id else f"mal_{a.mal_id}",
            "mal_id": a.mal_id,
            "title": a.title_romaji,
            "episodes": a.episodes or 0,
            "watched_episodes": ul.episodes_watched or 0,
            "format": a.format or "TV",
            "genres": [g.get('name') for g in a.genres] if a.genres and isinstance(a.genres, list) else [],
            "cover_image": a.image_url,
            "score": ul.score,
            "rank": a.popularity or 0
        }

@app.get("/api/user/preferences")
def get_preferences(username: str = Depends(get_current_user)):
    with db.get_db() as session:
        user = session.query(db.User).filter(func.lower(db.User.username) == func.lower(username)).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        return {
            "watch_rate_per_day": user.watch_rate_per_day or 3,
            "theme": user.custom_theme_selection or "NEURAL_DARK"
        }

@app.patch("/api/user/preferences")
def update_preferences(data: PreferencesUpdate, username: str = Depends(get_current_user)):
    with db.get_db() as session:
        update_data = {}
        if data.watch_rate_per_day is not None:
            update_data["watch_rate_per_day"] = data.watch_rate_per_day
        if data.theme is not None:
            update_data["custom_theme_selection"] = data.theme
            
        if update_data:
            session.query(db.User).filter(func.lower(db.User.username) == func.lower(username)).update(update_data)
            session.commit()
        return {"ok": True}

@app.get("/api/anime/summary")
@limiter.limit("30/minute")
async def get_episode_summary(
    request: Request,
    idMal: int = Query(..., ge=1),
    episode: int = Query(..., ge=1, le=50000),
):
    import httpx
    # Phase 4: 60min TTL for episode summaries — reduces Jikan load during AniList outages
    cache_key = f"ep_summary:{idMal}:{episode}"
    cached = await cache.get(cache_key)
    if cached:
        return cached
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.get(f"https://api.jikan.moe/v4/anime/{idMal}/episodes/{episode}")
        if r.status_code == 200:
            data = r.json().get('data', {})
            synopsis = data.get('synopsis')
            result = {"synopsis": synopsis} if synopsis else {"synopsis": "No spoiler-free summary available for this episode."}
            await cache.set(cache_key, result, ttl=3600)  # 60min: episode summaries
            return result
        return {"synopsis": "Could not fetch summary from Jikan API."}
    except Exception as e:
        sentry_sdk.capture_exception(e)
        return {"synopsis": "Error connecting to community API."}

# ── Seasonal Charts ────────────────────────────────────────────────────────────
@app.get("/api/anime/seasonal")
@limiter.limit("30/minute")
async def get_seasonal(
    request: Request,
    year: int = Query(..., ge=1900, le=2100),
    season: str = Query(..., min_length=4, max_length=10),
    page: int = Query(default=1, ge=1, le=500),
):
    normalized_season = season.strip().upper()
    if normalized_season not in {s.value for s in SeasonEnum}:
        raise HTTPException(status_code=422, detail="season must be one of WINTER, SPRING, SUMMER, FALL")
    try:
        result = await al.fetch_seasonal_intel(year, normalized_season, page)
        return JSONResponse(status_code=200, content=result)
    except ScheduleFetchError as e:
        request_id = _get_or_create_request_id(request)
        logger.warning("Seasonal catalog unavailable (request_id=%s): %s", request_id, e)
        sentry_sdk.capture_exception(e)
        return JSONResponse(
            status_code=503,
            content={"error": "schedule_unavailable", "message": "Seasonal catalog service temporarily unavailable.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )
    except Exception as e:
        request_id = _get_or_create_request_id(request)
        logger.exception("Seasonal endpoint failed (request_id=%s): %s", request_id, e)
        sentry_sdk.capture_exception(e)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "message": "An internal server error occurred.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )

@app.get("/api/anime/top")
@limiter.limit("30/minute")
async def get_top_anime(
    request: Request,
    page: int = Query(default=1, ge=1, le=500),
    per_page: int = Query(default=50, ge=1, le=50),
    genre: Optional[str] = Query(default=None, max_length=64),
    year: Optional[int] = Query(default=None, ge=1900, le=2100),
):
    data, page_info = await al.fetch_anilist_top(page, per_page, genre, year)
    return {"data": data, "pageInfo": page_info}

@app.get("/api/anime/relations/smart")
@limiter.limit("30/minute")
async def get_smart_relations(request: Request, idMal: int = Query(..., ge=1)):
    return {"data": await al.fetch_anilist_relations(idMal)}





# ── Custom Fields (Tags, Notes, Sub-scores) ────────────────────────────────────
class CustomFieldsUpdate(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    anime_id: Optional[Union[int, str]] = None
    anilist_id: Optional[int] = Field(default=None, ge=1)
    mal_id: Optional[int] = Field(default=None, ge=1)
    custom_tags: Optional[str] = Field(default=None, max_length=500)
    private_notes: Optional[str] = Field(default=None, max_length=5000)
    score_story: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)
    score_art: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)
    score_sound: Optional[float] = Field(default=None, ge=0.0, le=10.0, allow_inf_nan=False)

@app.post("/api/collection/custom")
def update_custom_fields(data: CustomFieldsUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    anilist_id, mal_id = _parse_namespaced_ids(data.anime_id, anilist_id=data.anilist_id, mal_id=data.mal_id)
    if anilist_id is None and mal_id is None:
        raise HTTPException(status_code=400, detail="Either anilist_id or mal_id is required.")

    partial_kwargs: dict[str, Any] = {}
    for field_name in ("custom_tags", "private_notes", "score_story", "score_art", "score_sound"):
        if field_name in data.model_fields_set:
            partial_kwargs[field_name] = getattr(data, field_name)

    if not db.update_custom_fields(
        data.username,
        data.anime_id,
        anilist_id=anilist_id,
        mal_id=mal_id,
        **partial_kwargs,
    ):
        raise HTTPException(status_code=404, detail="Anime not found in master records.")
    return {"message": "Custom fields updated"}

# ── Global Theme ───────────────────────────────────────────────────────────────
@app.get("/api/user/theme/seasonal")
def get_seasonal_toggle(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    return {"enabled": db.get_seasonal_theme_enabled(username)}

class SeasonalToggleUpdate(BaseModel):
    username: str
    enabled: bool

@app.post("/api/user/theme/seasonal")
def set_seasonal_toggle(data: SeasonalToggleUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    db.set_seasonal_theme_enabled(data.username, data.enabled)
    return {"message": "Seasonal theme preference updated"}

@app.get("/api/user/theme/selection")
def get_theme_selection(username: str, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    return {"selection": db.get_custom_theme_selection(username)}

class ThemeSelectionUpdate(BaseModel):
    username: str
    selection: str

@app.post("/api/user/theme/selection")
def set_theme_selection(data: ThemeSelectionUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    db.set_custom_theme_selection(data.username, data.selection)
    return {"message": "Theme selection updated"}

# ── Profile Personalization ────────────────────────────────────────────────────
class ProfileUpdate(BaseModel):
    username: str
    banner_url: Optional[str] = None
    pfp_url: Optional[str] = None
    theme_color: Optional[str] = None
    atmosphere_url: Optional[str] = None
    is_public: Optional[bool] = None
    list_is_public: Optional[bool] = None
    profile_visibility: Optional[str] = None
    list_visibility: Optional[str] = None


def _parse_visibility_flag(bool_val: Optional[bool], str_val: Optional[str]) -> Optional[bool]:
    if bool_val is not None:
        return bool_val
    if str_val is None:
        return None
    normalized = str_val.strip().upper()
    if normalized == "PUBLIC":
        return True
    if normalized == "PRIVATE":
        return False
    raise HTTPException(status_code=400, detail="Visibility must be PUBLIC or PRIVATE.")


@app.post("/api/profile/update")
def update_profile(data: ProfileUpdate, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, data.username)
    safe_banner = validate_profile_image_url(data.banner_url, current_user)
    safe_pfp = validate_profile_image_url(data.pfp_url, current_user)
    safe_atmosphere = validate_profile_image_url(data.atmosphere_url, current_user)
    safe_color = validate_theme_color(data.theme_color)
    resolved_is_public = _parse_visibility_flag(data.is_public, data.profile_visibility)
    resolved_list_is_public = _parse_visibility_flag(data.list_is_public, data.list_visibility)
    visibility_kwargs = {}
    if resolved_is_public is not None:
        visibility_kwargs["is_public"] = resolved_is_public
    if resolved_list_is_public is not None:
        visibility_kwargs["list_is_public"] = resolved_list_is_public
    db.update_user_profile(
        current_user,
        banner_url=safe_banner,
        pfp_url=safe_pfp,
        theme_color=safe_color,
        atmosphere_url=safe_atmosphere,
        **visibility_kwargs,
    )
    return {"message": "Profile updated"}

# ── Account Termination ───────────────────────────────────────────────────────
@app.delete("/api/user/account")
def delete_account(username: str, request: Request, response: Response, current_user: str = Depends(get_current_user)):
    verify_owner(current_user, username)
    db.delete_user_account(username)
    _revoke_session_tokens(request, response)
    return {"message": "IDENTITY_TERMINATED"}

# ── Data Import Helpers ────────────────────────────────────────────────────────
from fastapi import UploadFile, File
import defusedxml.ElementTree as DefusedET
from defusedxml.common import DefusedXmlException
from difflib import SequenceMatcher
import html as _html
import math as _math

from fastapi import BackgroundTasks
import time

MAX_IMPORT_FILE_SIZE = 10 * 1024 * 1024  # 10 MB
IMPORT_CHUNK_SIZE = 64 * 1024
MAX_IMPORT_ROWS = 5000
MAX_TITLE_RESOLUTION_LOOKUPS = 50

IMPORT_STATUS_MAP = {
    "watching": "Watching",
    "current": "Watching",
    "completed": "Completed",
    "planned": "Plan to Watch",
    "planning": "Plan to Watch",
    "plan to watch": "Plan to Watch",
    "plan_to_watch": "Plan to Watch",
    "dropped": "Dropped",
    "on-hold": "On Hold",
    "on_hold": "On Hold",
    "on hold": "On Hold",
    "paused": "On Hold",
    "to-watch": "Plan to Watch",
    "to_watch": "Plan to Watch",
    "1": "Watching",
    "2": "Completed",
    "3": "On Hold",
    "4": "Dropped",
    "6": "Plan to Watch",
}


async def _read_bounded_import_bytes(file: UploadFile, max_bytes: Optional[int] = None) -> bytes:
    limit = MAX_IMPORT_FILE_SIZE if max_bytes is None else max_bytes
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(IMPORT_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=f"Import file exceeds maximum allowed size ({limit // (1024 * 1024)} MB).",
            )
        chunks.append(chunk)
    content = b"".join(chunks)
    if not content:
        raise HTTPException(status_code=400, detail="Import file is empty.")
    return content


def _safe_positive_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, float) and (not _math.isfinite(val) or not val.is_integer()):
        return None
    if isinstance(val, (int, str, float)):
        try:
            parsed = int(val)
        except (ValueError, TypeError):
            return None
        return parsed if parsed > 0 else None
    return None


def _safe_nonneg_int(val: Any, *, max_val: int = 50000) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, float) and not _math.isfinite(val):
        return None
    if isinstance(val, (int, str, float)):
        try:
            parsed = int(val)
        except (ValueError, TypeError):
            return None
        if 0 <= parsed <= max_val:
            return parsed
    return None


def _safe_score(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, str)):
        try:
            parsed = float(val)
        except (ValueError, TypeError):
            return None
        if _math.isfinite(parsed) and 0.0 <= parsed <= 10.0:
            return parsed
    return None


def _safe_str(val: Any, *, max_len: int) -> Optional[str]:
    if not isinstance(val, str):
        return None
    if len(val) > max_len:
        return None
    return val


def _parse_mal_xml_entries(content: bytes) -> list[dict[str, Any]]:
    try:
        root = DefusedET.fromstring(content)
    except (DefusedET.ParseError, DefusedXmlException, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid or unsafe XML file")

    anime_elements = list(root.iter("anime"))
    if len(anime_elements) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"Import exceeds maximum of {MAX_IMPORT_ROWS} entries.",
        )

    import_list: list[dict[str, Any]] = []
    for anime in anime_elements:
        try:
            title = (anime.findtext("series_title") or "")[:500]
            mal_id = _safe_positive_int(anime.findtext("series_animedb_id"))
            if mal_id is None:
                continue
            status_raw = (anime.findtext("my_status") or "").strip().lower()
            status_val = IMPORT_STATUS_MAP.get(status_raw, "Plan to Watch")
            score_val = _safe_score(anime.findtext("my_score") or 0)
            episodes_val = _safe_nonneg_int(anime.findtext("series_episodes") or 0)
            watched_val = _safe_nonneg_int(anime.findtext("my_watched_episodes") or 0)

            import_list.append({
                "mal_id": mal_id,
                "anilist_id": None,
                "idMal": mal_id,
                "title": title,
                "status": status_val,
                "score": score_val if score_val is not None else 0.0,
                "episodes": episodes_val if episodes_val is not None else 0,
                "progress": watched_val if watched_val is not None else 0,
            })
        except Exception:
            continue
    return import_list


def _parse_animeschedule_json_payload(
    content: bytes,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    try:
        text_body = content.decode("utf-8")
        data = json.loads(text_body)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise HTTPException(status_code=400, detail="INVALID_JSON_STREAM // CORRUPTED_FILE")

    is_anihub_collection = False
    is_animeschedule_shows = False
    if isinstance(data, dict):
        if "collection" in data:
            if not isinstance(data["collection"], list):
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            is_anihub_collection = True
            data = data["collection"]
        elif "animelist" in data:
            animelist_obj = data["animelist"]
            if not isinstance(animelist_obj, dict) or not isinstance(animelist_obj.get("shows"), dict):
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            shows_dict = animelist_obj["shows"]
            new_data = []
            for route, show_data in shows_dict.items():
                if not isinstance(route, str) or not isinstance(show_data, dict):
                    new_data.append(None)
                    continue
                copied = dict(show_data)
                if not isinstance(copied.get("title"), str) or not copied["title"].strip():
                    copied["title"] = route.replace("-", " ").title()
                new_data.append(copied)
            is_animeschedule_shows = True
            data = new_data
        elif "entries" in data:
            if not isinstance(data["entries"], list):
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            data = data["entries"]
        elif "anime" in data:
            if not isinstance(data["anime"], list):
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            data = data["anime"]
        elif "items" in data:
            if not isinstance(data["items"], list):
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            data = data["items"]
        else:
            list_values = [v for v in data.values() if isinstance(v, list)]
            if not list_values:
                raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")
            data = list_values[0]

    if not isinstance(data, list):
        raise HTTPException(status_code=400, detail="UNSUPPORTED_JSON_STRUCTURE")

    if len(data) > MAX_IMPORT_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"Import exceeds maximum of {MAX_IMPORT_ROWS} entries.",
        )

    EXPORTED_USER_FIELD_LIMITS = {
        "review": 10000,
        "seasons_json": 20000,
        "coop_friend_username": 64,
        "drop_reason": 500,
        "custom_tags": 500,
        "private_notes": 5000,
        "series_name": 255,
    }
    EXPORTED_SCORE_FIELDS = ("score_story", "score_art", "score_sound")

    import_list: list[dict[str, Any]] = []
    title_only_entries: list[dict[str, Any]] = []
    skipped_invalid = 0

    for item in data:
        if not isinstance(item, dict):
            skipped_invalid += 1
            continue

        raw_media = item.get("media")
        if raw_media is not None and not isinstance(raw_media, dict):
            skipped_invalid += 1
            continue
        media = raw_media or {}

        raw_media_title = media.get("title")
        if raw_media_title is not None and not isinstance(raw_media_title, dict):
            skipped_invalid += 1
            continue
        media_title = raw_media_title or {}

        raw_cover = media.get("coverImage")
        if raw_cover is not None and not isinstance(raw_cover, dict):
            skipped_invalid += 1
            continue
        media_cover = raw_cover or {}

        anilist_raw = item.get("anilist_id") if item.get("anilist_id") is not None else item.get("idAniList")
        mal_raw = (
            item.get("mal_id")
            if item.get("mal_id") is not None
            else (item.get("idMal") if item.get("idMal") is not None else media.get("idMal"))
        )

        anilist_id = _safe_positive_int(anilist_raw)
        mal_id = _safe_positive_int(mal_raw)
        if anilist_raw is not None and anilist_id is None:
            skipped_invalid += 1
            continue
        if mal_raw is not None and mal_id is None:
            skipped_invalid += 1
            continue

        if anilist_id is None and mal_id is None:
            fallback_raw = item.get("id") if item.get("id") is not None else media.get("id")
            if is_anihub_collection and item.get("anime_id") is not None:
                anilist_id = _safe_positive_int(item.get("anime_id"))
                if anilist_id is None:
                    skipped_invalid += 1
                    continue
            elif fallback_raw is not None:
                mal_id = _safe_positive_int(fallback_raw)
                if mal_id is None:
                    skipped_invalid += 1
                    continue

        title_candidate = (
            item.get("title")
            or media_title.get("romaji")
            or media_title.get("english")
        )
        clean_title = _safe_str(title_candidate, max_len=500) if title_candidate is not None else None

        entry: dict[str, Any] = {
            "anilist_id": anilist_id,
            "mal_id": mal_id,
        }
        if clean_title:
            entry["title"] = clean_title.strip()

        img_candidate = item.get("image_url") or media_cover.get("extraLarge")
        if img_candidate is not None:
            clean_img = _safe_str(img_candidate, max_len=2048)
            if clean_img is None:
                skipped_invalid += 1
                continue
            entry["image_url"] = clean_img

        if item.get("genres") is not None:
            raw_genres = item["genres"]
            if isinstance(raw_genres, str):
                if len(raw_genres) > 1000:
                    skipped_invalid += 1
                    continue
                entry["genres"] = raw_genres
            elif isinstance(raw_genres, list) and len(raw_genres) <= 50:
                entry["genres"] = raw_genres
            else:
                skipped_invalid += 1
                continue

        raw_status = item.get("status") or item.get("listStatus") or item.get("my_status")
        if raw_status is not None:
            if not isinstance(raw_status, str) or len(raw_status) > 64:
                skipped_invalid += 1
                continue
            mapped_status = IMPORT_STATUS_MAP.get(raw_status.strip().lower())
            if not mapped_status:
                skipped_invalid += 1
                continue
            entry["status"] = mapped_status

        if "score" in item:
            raw_score = item.get("score")
        elif "manualScore" in item:
            raw_score = item.get("manualScore")
        elif "averageScore" in item:
            raw_score = item.get("averageScore")
        else:
            raw_score = None
        if raw_score is not None:
            parsed_score = _safe_score(raw_score)
            if parsed_score is None:
                skipped_invalid += 1
                continue
            entry["score"] = parsed_score

        raw_eps = item.get("episodes") if "episodes" in item else media.get("episodes")
        if raw_eps is not None:
            parsed_eps = _safe_nonneg_int(raw_eps)
            if parsed_eps is None:
                skipped_invalid += 1
                continue
            entry["episodes"] = parsed_eps

        if "progress" in item:
            raw_prog = item.get("progress")
        elif "episodes_watched" in item:
            raw_prog = item.get("episodes_watched")
        else:
            raw_prog = item.get("episodesSeen")
        if raw_prog is not None:
            parsed_prog = _safe_nonneg_int(raw_prog)
            if parsed_prog is None:
                skipped_invalid += 1
                continue
            entry["progress"] = parsed_prog

        field_invalid = False
        for field, max_len in EXPORTED_USER_FIELD_LIMITS.items():
            if field in item and item[field] is not None:
                val = _safe_str(item[field], max_len=max_len)
                if val is None:
                    field_invalid = True
                    break
                entry[field] = val
        if not field_invalid:
            for sfield in EXPORTED_SCORE_FIELDS:
                if sfield in item and item[sfield] is not None:
                    val = _safe_score(item[sfield])
                    if val is None:
                        field_invalid = True
                        break
                    entry[sfield] = val
        if field_invalid:
            skipped_invalid += 1
            continue

        if anilist_id is None and mal_id is None:
            if is_animeschedule_shows and entry.get("title"):
                title_only_entries.append(entry)
            else:
                skipped_invalid += 1
            continue

        import_list.append(entry)

    return import_list, title_only_entries, skipped_invalid


def _lookup_local_ids_by_title(titles: list[str]) -> dict[str, tuple[Optional[int], Optional[int]]]:
    """Match titles against local `anime` and `id_mapping` tables without external API calls."""
    if not titles:
        return {}
    lowered_targets = [t.strip().lower() for t in titles if t and t.strip()]
    resolved: dict[str, tuple[Optional[int], Optional[int]]] = {}
    if not lowered_targets:
        return resolved

    with db.get_db() as session:
        rows = (
            session.query(
                db.Anime.anilist_id,
                db.Anime.mal_id,
                db.Anime.title_romaji,
                db.Anime.title_english,
            )
            .filter(
                (func.lower(db.Anime.title_romaji).in_(lowered_targets))
                | (func.lower(db.Anime.title_english).in_(lowered_targets))
            )
            .all()
        )
        for al_id, m_id, tr, te in rows:
            if al_id is None and m_id is None:
                continue
            for t in (tr, te):
                if isinstance(t, str) and t.strip():
                    resolved.setdefault(t.strip().lower(), (al_id, m_id))

        missing_lower = [t for t in lowered_targets if t not in resolved]
        if missing_lower:
            map_rows = session.execute(
                text(
                    "SELECT mal_id, anilist_id, title_romaji FROM id_mapping WHERE LOWER(title_romaji) = ANY(:titles)"
                ),
                {"titles": missing_lower},
            ).fetchall()
            for m_id, al_id, tr in map_rows:
                if (al_id is not None or m_id is not None) and isinstance(tr, str):
                    resolved.setdefault(tr.strip().lower(), (al_id, m_id))
    return resolved


async def _resolve_title_only_import_entries(
    entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Resolve title-only entries (e.g. AnimeSchedule shows) to real IDs or mark unmatched."""
    if not entries:
        return [], []

    titles = [e["title"] for e in entries if e.get("title")]
    local_matches = await asyncio.to_thread(_lookup_local_ids_by_title, titles)

    resolved_entries: list[dict[str, Any]] = []
    unmatched_titles: list[str] = []
    upstream_lookups = 0

    for entry in entries:
        title = entry["title"]
        key = title.strip().lower()
        match = local_matches.get(key)

        if not match and upstream_lookups < MAX_TITLE_RESOLUTION_LOOKUPS:
            upstream_lookups += 1
            try:
                candidates, _ = await al.fetch_anilist(query=title, mode="search", page=1, perPage=5)
                best_ratio = 0.0
                best_candidate = None
                for cand in candidates or []:
                    cand_title = str(cand.get("title") or "")
                    ratio = SequenceMatcher(None, key, cand_title.strip().lower()).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        best_candidate = cand
                if best_candidate and best_ratio >= 0.85:
                    cand_al = best_candidate.get("idAniList")
                    cand_mal = best_candidate.get("idMal")
                    if cand_al is not None or cand_mal is not None:
                        match = (cand_al, cand_mal)
            except Exception:
                match = None

        if match and (match[0] is not None or match[1] is not None):
            updated_entry = dict(entry)
            updated_entry["anilist_id"] = match[0]
            updated_entry["mal_id"] = match[1]
            resolved_entries.append(updated_entry)
        else:
            unmatched_titles.append(title)

    return resolved_entries, unmatched_titles


@app.post("/api/import/mal")
@limiter.limit("5/minute", key_func=_rate_limit_by_user_or_ip)
async def import_mal(username: str, request: Request, current_user: str = Depends(get_current_user), file: UploadFile = File(...)):
    verify_owner(current_user, username)
    content = await _read_bounded_import_bytes(file)

    try:
        import_list = await asyncio.to_thread(_parse_mal_xml_entries, content)
        if import_list:
            stats = await asyncio.to_thread(db.batch_import_anime, username, import_list)

            # Offload metadata fetch and weight recomputation to the worker
            arq_pool = getattr(request.app.state, "arq_pool", None)
            await enqueue_debounced_job(
                arq_pool,
                "fetch_missing_metadata",
                username,
                job_id_prefix="sync_meta",
                defer_by=2,
            )
            await enqueue_debounced_job(
                arq_pool,
                "compute_user_genre_weights",
                username,
                job_id_prefix="compute_weights",
                defer_by=10,
            )

            return {
                "message": "Import sequence initiated. Your collection will update shortly.",
                "username": username,
                "inserted": stats['inserted'],
                "updated": stats['updated'],
                "failed": stats['failed'],
            }

        return {"message": "No anime found to import.", "inserted": 0, "updated": 0, "failed": 0}
    except HTTPException:
        raise
    except Exception as exc:
        request_id = _get_or_create_request_id(request)
        logger.exception("[MAL Import Error] request_id=%s: %s", request_id, exc)
        sentry_sdk.capture_exception(exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Import failed due to an internal server error.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )

class AniListSyncRequest(BaseModel):
    anilist_username: Optional[str] = None
    confirm: bool = False
    username: Optional[str] = None


@app.get("/api/sync/anilist/config")
def get_anilist_sync_config(current_user: str = Depends(get_current_user)):
    return {"anilist_username": db.get_anilist_username(current_user)}


@app.get("/api/sync/anilist/preview")
@limiter.limit("15/minute", key_func=_rate_limit_by_user_or_ip)
async def preview_anilist_sync(anilist_username: str, request: Request, current_user: str = Depends(get_current_user)):
    clean_anilist = (anilist_username or "").strip()
    if not clean_anilist:
        raise HTTPException(status_code=400, detail="AniList username is required.")
    preview = await al.fetch_anilist_user_preview(clean_anilist)
    if not preview:
        raise HTTPException(status_code=404, detail=f"AniList user '{clean_anilist}' was not found.")
    return {
        "anilist_username": preview["name"],
        "avatar_url": preview.get("avatar_url"),
        "anime_count": preview.get("anime_count", 0),
        "episodes_watched": preview.get("episodes_watched", 0),
    }


@app.post("/api/sync/anilist", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("5/minute", key_func=_rate_limit_by_user_or_ip)
async def sync_anilist(
    data: AniListSyncRequest,
    request: Request,
    current_user: str = Depends(get_current_user),
):
    if data.username:
        verify_owner(current_user, data.username)

    clean_anilist = (data.anilist_username or "").strip()
    if not clean_anilist:
        raise HTTPException(status_code=400, detail="An explicit AniList username is required.")
    if not data.confirm:
        raise HTTPException(status_code=400, detail="Preview confirmation is required before syncing.")

    await asyncio.to_thread(db.set_anilist_username, current_user, clean_anilist)

    job_id = uuid.uuid4().hex
    initial_state = {
        "job_id": job_id,
        "username": current_user,
        "anilist_username": clean_anilist,
        "status": "queued",
        "total": 0,
        "processed": 0,
        "inserted": 0,
        "updated": 0,
        "failed": 0,
        "error": None,
    }
    await cache.set(f"sync_job:{job_id}", initial_state, ttl=3600)

    arq_pool = getattr(request.app.state, "arq_pool", None)
    if not arq_pool:
        initial_state["status"] = "failed"
        initial_state["error"] = "Background queue unavailable."
        await cache.set(f"sync_job:{job_id}", initial_state, ttl=3600)
        raise HTTPException(status_code=503, detail="Sync worker queue is unavailable.")

    try:
        await arq_pool.enqueue_job(
            "sync_anilist_collection",
            job_id,
            current_user,
            clean_anilist,
            _job_id=f"anilist_sync:{job_id}",
        )
    except Exception as exc:
        request_id = _get_or_create_request_id(request)
        logger.exception("Failed to enqueue AniList sync job (request_id=%s job_id=%s): %s", request_id, job_id, exc)
        sentry_sdk.capture_exception(exc)
        initial_state["status"] = "failed"
        initial_state["error"] = "Failed to enqueue AniList sync job."
        await cache.set(f"sync_job:{job_id}", initial_state, ttl=3600)
        raise HTTPException(status_code=503, detail="Failed to enqueue AniList sync job.")
    return {
        "message": "SYNC_QUEUED",
        "job_id": job_id,
        "status": "queued",
        "anilist_username": clean_anilist,
    }


@app.get("/api/sync/anilist/status/{job_id}")
@limiter.limit("60/minute", key_func=_rate_limit_by_user_or_ip)
async def get_anilist_sync_status(job_id: str, request: Request, current_user: str = Depends(get_current_user)):
    job_state = await cache.get(f"sync_job:{job_id}")
    if not job_state:
        raise HTTPException(status_code=404, detail="Sync job not found.")
    verify_owner(current_user, job_state.get("username", ""))
    return job_state

@app.post("/api/import/animeschedule")
@limiter.limit("5/minute", key_func=_rate_limit_by_user_or_ip)
async def import_animeschedule(username: str, request: Request, current_user: str = Depends(get_current_user), file: UploadFile = File(...)):
    verify_owner(current_user, username)
    content = await _read_bounded_import_bytes(file)

    try:
        import_list, title_only_entries, skipped_invalid = await asyncio.to_thread(
            _parse_animeschedule_json_payload, content
        )
        unmatched_titles: list[str] = []
        if title_only_entries:
            resolved_title_entries, unmatched_titles = await _resolve_title_only_import_entries(title_only_entries)
            import_list.extend(resolved_title_entries)

        if import_list:
            stats = await asyncio.to_thread(db.batch_import_anime, username, import_list)
            total_failed = stats['failed'] + skipped_invalid + len(unmatched_titles)
            arq_pool = getattr(request.app.state, "arq_pool", None)
            await enqueue_debounced_job(
                arq_pool,
                "fetch_missing_metadata",
                username,
                job_id_prefix="sync_meta",
                defer_by=2,
            )
            await enqueue_debounced_job(
                arq_pool,
                "compute_user_genre_weights",
                username,
                job_id_prefix="compute_weights",
                defer_by=10,
            )
            response_payload: dict[str, Any] = {
                "message": "IMPORT_SUCCESS // METADATA_SYNC_QUEUED",
                "inserted": stats['inserted'],
                "updated": stats['updated'],
                "failed": total_failed,
            }
            if unmatched_titles:
                response_payload["unmatched"] = unmatched_titles
            return response_payload

        return {
            "message": "NO_COMPATIBLE_ENTRIES_FOUND",
            "inserted": 0,
            "updated": 0,
            "failed": skipped_invalid + len(unmatched_titles),
            **({"unmatched": unmatched_titles} if unmatched_titles else {}),
        }
    except HTTPException:
        raise
    except Exception as exc:
        request_id = _get_or_create_request_id(request)
        logger.exception("[Import Error] request_id=%s: %s", request_id, exc)
        sentry_sdk.capture_exception(exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Import failed due to an internal server error.", "request_id": request_id},
            headers={"X-Request-Id": request_id},
        )

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
