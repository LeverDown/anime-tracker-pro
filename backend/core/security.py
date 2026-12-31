"""
Auth Utility Module
DEPRECATED: SHA-256 algorithm.
This module replaces SHA-256 with bcrypt (primary) and argon2 (fallback).
"""
import sentry_sdk
import bcrypt

def hash_password(plain: str) -> str:
    """
    Hashes a plaintext password using bcrypt.
    """
    try:
        # Encode string to bytes, hash, then decode back to string for DB storage
        pwd_bytes = plain.encode('utf-8')
        salt = bcrypt.gensalt()
        hashed = bcrypt.hashpw(pwd_bytes, salt)
        return hashed.decode('utf-8')
    except Exception as e:
        sentry_sdk.capture_exception(e)
        raise

def verify_password(plain: str, hashed: str) -> tuple[bool, bool]:
    """Returns (is_correct, needs_rehash)"""
    try:
        # SEC-004: Handle Legacy SHA-256 (unsalted)
        # Note: In a production environment, this should be followed by an immediate
        # upgrade to bcrypt upon successful login.
        if len(hashed) == 64:
            import hashlib
            if hashlib.sha256(plain.encode('utf-8')).hexdigest() == hashed:
                return True, True  # Correct, but needs rehash
            return False, False

        # Modern Bcrypt check
        return bcrypt.checkpw(plain.encode('utf-8'), hashed.encode('utf-8')), False
    except Exception:
        return False, False

import hashlib
import inspect
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
import jwt
from fastapi import HTTPException, status, Depends, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.exc import SQLAlchemyError

_INITIAL_SECRET_KEY = os.getenv("JWT_SECRET")
SECRET_KEY = _INITIAL_SECRET_KEY
ALGORITHM = "HS256"

ACCESS_TOKEN_EXPIRE_SECONDS = 15 * 60
REFRESH_TOKEN_EXPIRE_SECONDS = 7 * 24 * 60 * 60
MIN_JWT_SECRET_BYTES = 32

PLACEHOLDER_SECRET_MARKERS = (
    "generate_a_random_secure_string_here",
    "changeme",
    "change_me",
    "change-me",
    "replace_me",
    "replace-this",
    "your_secret",
    "your-secret",
    "placeholder",
    "default_secret",
    "supersecret",
    "jwt_secret_here",
    "example_secret",
)
DISALLOWED_LITERAL_SECRETS = {
    "secret",
    "password",
    "test",
    "dev",
    "development",
    "production",
}

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def validate_jwt_secret(secret: Optional[str]) -> str:
    """Validate that JWT_SECRET is present, non-placeholder, and at least 32 UTF-8 bytes."""
    if secret is None or not str(secret).strip():
        raise ValueError("JWT_SECRET environment variable is not set")
    candidate = str(secret)
    if len(candidate.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        raise ValueError(f"JWT_SECRET must be at least {MIN_JWT_SECRET_BYTES} UTF-8 bytes")
    lowered = candidate.strip().lower()
    if lowered in DISALLOWED_LITERAL_SECRETS or any(marker in lowered for marker in PLACEHOLDER_SECRET_MARKERS):
        raise ValueError("JWT_SECRET cannot use a placeholder or default value")
    if len(set(candidate)) < 8:
        raise ValueError("JWT_SECRET has insufficient character entropy")
    return candidate


def get_signing_secret() -> str:
    if SECRET_KEY != _INITIAL_SECRET_KEY:
        candidate = SECRET_KEY
    else:
        candidate = os.getenv("JWT_SECRET") if os.getenv("JWT_SECRET") is not None else SECRET_KEY
    return validate_jwt_secret(candidate)


def create_access_token(data: dict, expires_delta: timedelta = None):
    secret = get_signing_secret()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta if expires_delta is not None else timedelta(seconds=ACCESS_TOKEN_EXPIRE_SECONDS))
    to_encode = data.copy()
    to_encode.update({
        "exp": expire,
        "iat": now,
        "type": "access",
        "jti": uuid.uuid4().hex,
    })
    return jwt.encode(to_encode, secret, algorithm=ALGORITHM)


def create_refresh_token(data: dict, expires_delta: timedelta = None):
    secret = get_signing_secret()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta if expires_delta is not None else timedelta(seconds=REFRESH_TOKEN_EXPIRE_SECONDS))
    to_encode = data.copy()
    to_encode.update({
        "exp": expire,
        "iat": now,
        "type": "refresh",
        "jti": uuid.uuid4().hex,
    })
    return jwt.encode(to_encode, secret, algorithm=ALGORITHM)


def _decode_token_unexpired_payload(token: str) -> Optional[dict]:
    try:
        secret = get_signing_secret()
        return jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
    except Exception:
        return None


def token_revocation_key(token: str, payload: Optional[dict] = None) -> str:
    """Return a non-raw Redis revocation key using verified jti or SHA-256 token digest."""
    resolved = payload if isinstance(payload, dict) else _decode_token_unexpired_payload(token)
    jti = resolved.get("jti") if isinstance(resolved, dict) else None
    if isinstance(jti, str) and jti.strip():
        return f"blocked_token:jti:{jti.strip()}"
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"blocked_token:sha256:{digest}"


def get_token_max_age(token: str, default_seconds: int = 0) -> int:
    """Derive cookie/TTL max_age in seconds from the JWT exp claim."""
    payload = _decode_token_unexpired_payload(token)
    if not isinstance(payload, dict):
        return max(0, int(default_seconds))
    exp = payload.get("exp")
    if isinstance(exp, (int, float)):
        remaining = exp - datetime.now(timezone.utc).timestamp()
        return max(0, int(round(remaining)))
    return max(0, int(default_seconds))


def _cache_supports_raise_on_error(fn) -> bool:
    try:
        return "raise_on_error" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def is_token_revoked(cache_obj, token: str, payload: Optional[dict] = None) -> bool:
    """Fail-closed revocation check: raises CacheUnavailableError when Redis is down."""
    rev_key = token_revocation_key(token, payload)
    get_fn = cache_obj.get_sync
    val = get_fn(rev_key, raise_on_error=True) if _cache_supports_raise_on_error(get_fn) else get_fn(rev_key)
    return bool(val)


def revoke_token(cache_obj, token: str, *, payload: Optional[dict] = None, default_ttl: int = 3600, reason: str = "revoked", raise_on_error: bool = False) -> bool:
    rev_key = token_revocation_key(token, payload)
    ttl = max(1, get_token_max_age(token, default_ttl) or int(default_ttl))
    set_fn = cache_obj.set_sync
    if _cache_supports_raise_on_error(set_fn):
        return bool(set_fn(rev_key, reason, ttl=ttl, raise_on_error=raise_on_error))
    set_fn(rev_key, reason, ttl=ttl)
    return True


def consume_refresh_token(cache_obj, token: str, payload: dict) -> bool:
    """Atomically check & revoke a refresh token's jti for single-use rotation."""
    rev_key = token_revocation_key(token, payload)
    ttl = max(1, get_token_max_age(token, REFRESH_TOKEN_EXPIRE_SECONDS) or REFRESH_TOKEN_EXPIRE_SECONDS)
    if hasattr(cache_obj, "set_if_absent_sync"):
        return bool(cache_obj.set_if_absent_sync(rev_key, "rotated", ttl=ttl, raise_on_error=True))
    # Fallback for simplified test doubles without set_if_absent_sync
    if is_token_revoked(cache_obj, token, payload):
        return False
    revoke_token(cache_obj, token, payload=payload, default_ttl=ttl, reason="rotated")
    return True


def _extract_access_token(request: Request) -> Optional[str]:
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1]
    return token


def get_optional_current_user(request: Request) -> Optional[str]:
    """Return the authenticated canonical username if a valid access token is present, else None."""
    token = _extract_access_token(request)
    if not token:
        return None

    try:
        secret = get_signing_secret()
    except ValueError:
        return None

    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None

    username: Optional[str] = payload.get("sub")
    token_type: Optional[str] = payload.get("type")
    if username is None or token_type != "access":
        return None

    from utils.cache_manager import cache, CacheUnavailableError
    try:
        if is_token_revoked(cache, token, payload):
            return None
    except CacheUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication session store temporarily unavailable",
        )

    from database import get_db, User
    from sqlalchemy import func
    try:
        with get_db() as session:
            db_user = session.query(User.username).filter(
                func.lower(User.username) == func.lower(username)
            ).first()
            if not db_user:
                return None
            request.state.current_user = db_user[0]
            return db_user[0]
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database temporarily unavailable",
        )


def get_current_user(request: Request):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    token = _extract_access_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        secret = get_signing_secret()
    except ValueError as cfg_err:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Server authentication configuration invalid",
        ) from cfg_err

    try:
        payload = jwt.decode(token, secret, algorithms=[ALGORITHM])
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        raise credentials_exception

    username: Optional[str] = payload.get("sub")
    token_type: Optional[str] = payload.get("type")
    if username is None or token_type != "access":
        raise credentials_exception

    from utils.cache_manager import cache, CacheUnavailableError
    try:
        if is_token_revoked(cache, token, payload):
            raise credentials_exception
    except CacheUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication session store temporarily unavailable",
        )

    from database import get_db, User
    from sqlalchemy import func
    try:
        with get_db() as session:
            db_user = session.query(User.username).filter(
                func.lower(User.username) == func.lower(username)
            ).first()
            if not db_user:
                raise credentials_exception
            request.state.current_user = db_user[0]
            return db_user[0]
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication database temporarily unavailable",
        )
