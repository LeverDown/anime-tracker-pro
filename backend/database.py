import os
import json
import uuid
import sentry_sdk
from datetime import datetime
from sqlalchemy import create_engine, Column, Integer, String, Float, Text, DateTime, ForeignKey, Boolean, func, text, UniqueConstraint, Index, or_
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.dialects.postgresql import UUID, insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy import JSON
from typing import Any, Optional, NamedTuple
from contextlib import contextmanager

# DEPRECATED [Phase 1]: SHA-256 auth removed. See backend/core/security.py.
from core.security import hash_password, verify_password
from core.settings import get_settings

_settings = get_settings()
DATABASE_URL = _settings.database_url
DB_POOL_SIZE = _settings.db_pool_size
DB_MAX_OVERFLOW = _settings.db_max_overflow
DB_POOL_TIMEOUT = _settings.db_pool_timeout
DB_POOL_RECYCLE = _settings.db_pool_recycle


def _parse_int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default

# Use pool_pre_ping + pool_recycle + explicit pool sizing/timeout from env
_engine_kwargs: dict[str, Any] = {
    "pool_pre_ping": True,
    "pool_recycle": DB_POOL_RECYCLE,
}
if not DATABASE_URL.startswith("sqlite"):
    _engine_kwargs.update({
        "pool_size": DB_POOL_SIZE,
        "max_overflow": DB_MAX_OVERFLOW,
        "pool_timeout": DB_POOL_TIMEOUT,
    })

engine = create_engine(DATABASE_URL, **_engine_kwargs)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# --- Domain Types ---
class AnimeListEntry(NamedTuple):
    """Typed return value for get_user_anime().

    Field order is locked — main.py consumers still use positional access
    (item[N]) during the phased migration to named access. Do NOT reorder
    fields until every item[N] call site in main.py has been updated.
    """
    username: str
    anime_id: Optional[int]
    title: str
    image_url: Optional[str]
    status: str
    score: Optional[float]
    episodes: Optional[int]
    genres: str
    review: Optional[str]
    progress: Optional[int]
    seasons_json: Optional[str]
    coop_friend_username: Optional[str]
    drop_reason: Optional[str]
    idMal: Optional[int]
    custom_tags: Optional[str]
    private_notes: Optional[str]
    score_story: Optional[float]
    score_art: Optional[float]
    score_sound: Optional[float]
    series_name: Optional[str]
    season_year: Optional[int]
    anilist_id: Optional[int] = None

# Canonical Models
class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("ix_users_username_lower", text("LOWER(username)"), unique=True),
        Index(
            "ix_users_email_lower",
            text("LOWER(email)"),
            unique=True,
            postgresql_where=text("email IS NOT NULL"),
        ),
    )
    username = Column(String, primary_key=True)
    password = Column(String)
    email = Column(String)
    theme_url = Column(Text)
    banner_url = Column(Text)
    pfp_url = Column(Text)
    theme_color = Column(String, default='#ff0055')
    atmosphere_url = Column(Text)
    seasonal_theme_enabled = Column(Integer, default=0)
    custom_theme_selection = Column(String, default='Personal')
    watch_rate_per_day = Column(Integer, default=3)
    # Visibility controls persisted server-side
    is_public = Column(Boolean, default=True, server_default=text("true"), nullable=False)
    list_is_public = Column(Boolean, default=True, server_default=text("true"), nullable=False)
    # Phase 6: User display title preference ('english' | 'romaji' | 'native')
    title_preference = Column(String(16), default='english', nullable=True)
    anilist_username = Column(String, nullable=True)
    # S-1 Fix: Pre-computed genre weight vector for recommendation engine
    # Updated by ARQ worker on every collection mutation. Null = new user (cold start).
    genre_weights = Column(JSON, nullable=True)

# --- CANONICAL SCHEMA MODELS ---
class Anime(Base):
    __tablename__ = "anime"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mal_id = Column(Integer, unique=True, nullable=True)
    anilist_id = Column(Integer, unique=True, nullable=True)
    title_romaji = Column(String)
    title_english = Column(String)
    # Phase 6: additional title columns
    title_native = Column(Text, nullable=True)          # Kanji/native-script title
    title_sort = Column(Text, nullable=True)             # Normalised sort key (compute_sort_title)
    title_source = Column(String(16), default='official', nullable=True)  # 'official' | 'community'
    image_url = Column(String)
    format = Column(String)
    status = Column(String)
    score = Column(Float)
    popularity = Column(Integer)
    synopsis = Column(Text)
    episodes = Column(Integer)
    genres = Column(JSON)
    trailer_url = Column(String)
    last_sync_attempt = Column(DateTime, nullable=True)
    season_year = Column(Integer, nullable=True)   # AniList seasonYear — used for stack ordering
    series_name = Column(Text, nullable=True)       # Canonical franchise group key (graph-derived)

class UserAnimeList(Base):
    __tablename__ = "user_anime_list"
    __table_args__ = (
        UniqueConstraint('user_id', 'anime_id', name='uq_user_anime_list_user_id_anime_id'),
    )
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String, ForeignKey("users.username"))
    anime_id = Column(UUID(as_uuid=True), ForeignKey("anime.id"), index=True)
    status = Column(String)
    score = Column(Float)
    episodes_watched = Column(Integer, default=0)
    is_favorite = Column(Boolean, default=False)
    # Extra fields for RDS compatibility
    review = Column(Text)
    seasons_json = Column(Text)
    coop_friend_username = Column(Text)
    drop_reason = Column(Text)
    custom_tags = Column(Text)
    private_notes = Column(Text)
    score_story = Column(Float)
    score_art = Column(Float)
    score_sound = Column(Float)
    series_name = Column(Text)


# Phase 5: ID Mapping table — resolves MAL ↔ AniList IDs locally
class IdMapping(Base):
    __tablename__ = "id_mapping"
    id = Column(Integer, primary_key=True, autoincrement=True)
    mal_id = Column(Integer, unique=True, nullable=False, index=True)
    anilist_id = Column(Integer, nullable=True, index=True)
    kitsu_id = Column(Text, nullable=True)
    # confidence: 'verified' | 'inferred' | 'missing'
    confidence = Column(String(16), nullable=False, default='missing')
    title_romaji = Column(Text, nullable=True)  # Stored for fuzzy matching reference
    last_checked = Column(DateTime, server_default=func.now())
    created_at = Column(DateTime, server_default=func.now())

class ProviderCache(Base):
    __tablename__ = "provider_cache"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider = Column(String)
    external_id = Column(String)
    payload = Column(JSON)
    fetched_at = Column(DateTime, server_default=func.now())
    ttl_seconds = Column(Integer, default=3600)

class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    filename = Column(String, primary_key=True)
    owner_username = Column(String, ForeignKey("users.username", ondelete="CASCADE"), nullable=False, index=True)
    created_at = Column(DateTime, server_default=func.now())

class WatchHistory(Base):
    __tablename__ = "watch_history"
    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String, ForeignKey("users.username"))
    anime_id = Column(UUID(as_uuid=True), ForeignKey("anime.id"))
    episode_num = Column(Integer)
    timestamp = Column(DateTime, server_default=func.now())

@contextmanager
def get_db():
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def init_db():
    # Ensure all tables are created in the database
    Base.metadata.create_all(bind=engine)

def resolve_anime_uuid(
    session: Session,
    external_id: Any = None,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> Optional[uuid.UUID]:
    """Resolve explicit anilist_id/mal_id or namespaced IDs without crossing ID spaces."""
    if anilist_id is not None:
        anime = session.query(Anime.id).filter(Anime.anilist_id == anilist_id).first()
        if anime:
            return anime[0]
    if mal_id is not None:
        anime = session.query(Anime.id).filter(Anime.mal_id == mal_id).first()
        if anime:
            return anime[0]
    if anilist_id is not None or mal_id is not None:
        return None

    if isinstance(external_id, str):
        if external_id.startswith("anilist_"):
            raw = external_id.split("_", 1)[1]
            if raw.isdigit():
                anime = session.query(Anime.id).filter(Anime.anilist_id == int(raw)).first()
                if anime:
                    return anime[0]
        elif external_id.startswith("mal_"):
            raw = external_id.split("_", 1)[1]
            if raw.isdigit():
                anime = session.query(Anime.id).filter(Anime.mal_id == int(raw)).first()
                if anime:
                    return anime[0]
    return None

def add_user(username, password, email):
    clean_username = (username or "").strip()
    clean_email = (email or "").strip().lower()
    if not clean_username:
        return False
    with get_db() as session:
        try:
            filters = [func.lower(User.username) == func.lower(clean_username)]
            if clean_email:
                filters.append(func.lower(User.email) == func.lower(clean_email))
            existing = session.query(User).filter(or_(*filters)).first()
            if existing:
                return False
            new_user = User(
                username=clean_username,
                password=hash_password(password),
                email=clean_email or None,
            )
            session.add(new_user)
            session.commit()
            return True
        except Exception as e:
            session.rollback()
            sentry_sdk.capture_exception(e)
            return False

def login_user(username, password):
    identifier = (username or "").strip()
    if not identifier:
        return False, False, None
    with get_db() as session:
        # Allow login by username OR email (case-insensitive)
        user = session.query(User).filter(
            (func.lower(User.username) == func.lower(identifier)) |
            (func.lower(User.email) == func.lower(identifier))
        ).first()
        
        if user:
            is_valid, needs_rehash = verify_password(password, user.password)
            if not is_valid:
                import logging as _logging
                from core.logging import redact_identifier
                _logging.getLogger(__name__).warning("Authentication password mismatch (%s)", redact_identifier(user.username))
                return False, False, None
            return True, needs_rehash, user.username
            
        import logging as _logging
        from core.logging import redact_identifier
        _logging.getLogger(__name__).warning("Authentication user lookup miss (%s)", redact_identifier(identifier))
        return False, False, None

def get_user_theme(username):
    with get_db() as session:
        user = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        return user.theme_url if user else None

def set_user_theme(username, theme_url):
    with get_db() as session:
        user = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        if not user:
            return
        old_theme = user.theme_url
        new_theme = theme_url if theme_url else None
        user.theme_url = new_theme
        session.commit()

        if old_theme and old_theme != new_theme:
            _cleanup_owned_upload_if_unreferenced(session, old_theme, user.username)
            session.commit()

def get_seasonal_theme_enabled(username):
    with get_db() as session:
        user = session.query(User).filter(User.username == username).first()
        return bool(user.seasonal_theme_enabled) if user else False

def set_seasonal_theme_enabled(username, enabled):
    with get_db() as session:
        session.query(User).filter(User.username == username).update({"seasonal_theme_enabled": 1 if enabled else 0})
        session.commit()

def get_custom_theme_selection(username):
    with get_db() as session:
        user = session.query(User).filter(User.username == username).first()
        return user.custom_theme_selection if user else 'Personal'

def set_custom_theme_selection(username, selection):
    with get_db() as session:
        session.query(User).filter(User.username == username).update({"custom_theme_selection": selection})
        session.commit()


def get_anilist_username(username: str) -> Optional[str]:
    with get_db() as session:
        user = session.query(User.anilist_username).filter(func.lower(User.username) == func.lower(username)).first()
        return user[0] if user and user[0] else None


def set_anilist_username(username: str, anilist_username: Optional[str]) -> Optional[str]:
    cleaned = anilist_username.strip() if isinstance(anilist_username, str) and anilist_username.strip() else None
    with get_db() as session:
        session.query(User).filter(func.lower(User.username) == func.lower(username)).update(
            {"anilist_username": cleaned},
            synchronize_session=False,
        )
        session.commit()
    return cleaned



def _find_anime_by_ids(
    session: Session,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> Optional[Anime]:
    """Look up an Anime strictly within each ID space; never compare None."""
    if anilist_id is not None:
        anime = session.query(Anime).filter(Anime.anilist_id == anilist_id).first()
        if anime:
            return anime
    if mal_id is not None:
        anime = session.query(Anime).filter(Anime.mal_id == mal_id).first()
        if anime:
            return anime
    return None


def save_anime_to_db(
    username: str,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
    status: Optional[str] = None,
    score: Optional[float] = None,
    coop_friend_username: Optional[str] = None,
    drop_reason: Optional[str] = None,
    catalog_data: Optional[dict] = None,
) -> uuid.UUID:
    """Upsert a user's anime list entry using conflict-safe DB operations.

    Shared catalog metadata on `anime` is populated only from server-side
    `catalog_data` and never overwritten from client payloads.
    """
    server_meta = catalog_data or {}
    resolved_anilist_id = anilist_id if anilist_id is not None else server_meta.get("idAniList")
    resolved_mal_id = mal_id if mal_id is not None else server_meta.get("idMal")

    if resolved_anilist_id is None and resolved_mal_id is None:
        raise ValueError("Either anilist_id or mal_id is required")

    with get_db() as session:
        anime = _find_anime_by_ids(session, anilist_id=resolved_anilist_id, mal_id=resolved_mal_id)

        if not anime:
            title_english = server_meta.get("title_english")
            title_romaji = server_meta.get("title_romaji") or server_meta.get("title")
            title_native = server_meta.get("title_native")
            title_sort = None
            if title_english or title_romaji:
                from utils.title_utils import compute_sort_title
                title_sort = compute_sort_title(title_english or title_romaji)

            genres_val = server_meta.get("genres")
            if isinstance(genres_val, str):
                genres_val = [{"name": g.strip()} for g in genres_val.split(",") if g.strip()]

            images = server_meta.get("images") or {}
            jpg_images = images.get("jpg") or {}
            server_image_url = jpg_images.get("large_image_url") or jpg_images.get("image_url") or server_meta.get("image_url")

            candidate = Anime(
                id=uuid.uuid4(),
                anilist_id=resolved_anilist_id,
                mal_id=resolved_mal_id,
                title_romaji=title_romaji,
                title_english=title_english,
                title_native=title_native,
                title_sort=title_sort,
                image_url=server_image_url,
                format=server_meta.get("type") or server_meta.get("format"),
                episodes=server_meta.get("episodes"),
                season_year=server_meta.get("year") or server_meta.get("season_year"),
                genres=genres_val,
                status=server_meta.get("status") or "FINISHED",
                series_name=server_meta.get("series_name"),
            )
            try:
                with session.begin_nested():
                    session.add(candidate)
                    session.flush()
                anime = candidate
            except IntegrityError:
                anime = _find_anime_by_ids(
                    session,
                    anilist_id=resolved_anilist_id,
                    mal_id=resolved_mal_id,
                )
                if not anime:
                    raise
        else:
            # Fill missing server-verified IDs/metadata only (never overwrite from client input)
            if resolved_anilist_id is not None and anime.anilist_id is None:
                if not session.query(Anime.id).filter(Anime.anilist_id == resolved_anilist_id).first():
                    anime.anilist_id = resolved_anilist_id
            if resolved_mal_id is not None and anime.mal_id is None:
                if not session.query(Anime.id).filter(Anime.mal_id == resolved_mal_id).first():
                    anime.mal_id = resolved_mal_id
            if server_meta:
                if anime.title_english is None and server_meta.get("title_english"):
                    anime.title_english = server_meta["title_english"]
                if anime.title_romaji is None and (server_meta.get("title_romaji") or server_meta.get("title")):
                    anime.title_romaji = server_meta.get("title_romaji") or server_meta.get("title")
                if anime.title_native is None and server_meta.get("title_native"):
                    anime.title_native = server_meta["title_native"]
                if anime.episodes is None and server_meta.get("episodes") is not None:
                    anime.episodes = server_meta["episodes"]
                if anime.season_year is None and (server_meta.get("year") or server_meta.get("season_year")):
                    anime.season_year = server_meta.get("year") or server_meta.get("season_year")
                if anime.format is None and (server_meta.get("type") or server_meta.get("format")):
                    anime.format = server_meta.get("type") or server_meta.get("format")
                if not anime.image_url:
                    images = server_meta.get("images") or {}
                    jpg_images = images.get("jpg") or {}
                    server_img = jpg_images.get("large_image_url") or jpg_images.get("image_url") or server_meta.get("image_url")
                    if server_img:
                        anime.image_url = server_img
                if not anime.genres and server_meta.get("genres"):
                    anime.genres = server_meta["genres"]
                if anime.series_name is None and server_meta.get("series_name"):
                    anime.series_name = server_meta["series_name"]

        initial_status = status or "Plan to Watch"
        initial_score = score if score is not None else 0.0
        server_episodes = anime.episodes or 0
        completed_progress = server_episodes if initial_status == "Completed" else 0
        season_ref_id = anime.anilist_id or anime.mal_id
        initial_season = [{"id": season_ref_id, "name": "Season 1 (Main)", "total": server_episodes, "watched": completed_progress}]

        insert_vals = {
            "id": uuid.uuid4(),
            "user_id": username,
            "anime_id": anime.id,
            "status": initial_status,
            "score": initial_score,
            "episodes_watched": completed_progress,
            "review": "",
            "seasons_json": json.dumps(initial_season),
            "coop_friend_username": coop_friend_username if coop_friend_username else None,
            "drop_reason": drop_reason if drop_reason else None,
            "series_name": None,
        }
        update_set: dict[str, Any] = {}
        if status is not None:
            update_set["status"] = status
        if score is not None:
            update_set["score"] = score
        if status == "Completed":
            update_set["episodes_watched"] = server_episodes
        if coop_friend_username is not None:
            update_set["coop_friend_username"] = coop_friend_username if coop_friend_username != "" else None
        if drop_reason is not None:
            update_set["drop_reason"] = drop_reason if drop_reason != "" else None

        if update_set:
            stmt = pg_insert(UserAnimeList).values(**insert_vals).on_conflict_do_update(
                constraint="uq_user_anime_list_user_id_anime_id",
                set_=update_set,
            )
        else:
            stmt = pg_insert(UserAnimeList).values(**insert_vals).on_conflict_do_nothing(
                constraint="uq_user_anime_list_user_id_anime_id",
            )
        session.execute(stmt)
        session.commit()
        return anime.id

def get_user_anime(username, status_filter):
    with get_db() as session:
        query = session.query(
            UserAnimeList.user_id,
            UserAnimeList.status,
            UserAnimeList.score,
            UserAnimeList.episodes_watched,
            UserAnimeList.seasons_json,
            UserAnimeList.coop_friend_username,
            UserAnimeList.drop_reason,
            UserAnimeList.review,
            UserAnimeList.custom_tags,
            UserAnimeList.private_notes,
            UserAnimeList.score_story,
            UserAnimeList.score_art,
            UserAnimeList.score_sound,
            UserAnimeList.series_name.label("user_series_name"),
            Anime.series_name.label("anime_series_name"),
            Anime.anilist_id,
            Anime.mal_id,
            Anime.genres,
            Anime.title_english,
            Anime.title_romaji,
            Anime.title_native,
            Anime.image_url,
            Anime.episodes,
            Anime.season_year
        ).join(Anime, UserAnimeList.anime_id == Anime.id).filter(func.lower(UserAnimeList.user_id) == func.lower(username))
        
        if status_filter != "All":
            query = query.filter(UserAnimeList.status == status_filter)
        results = query.all()
        
        # Phase 6: fetch user's title preference (default 'english')
        user_obj = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        pref = (user_obj.title_preference if user_obj else None) or "english"
        
        from utils.title_utils import get_display_title
        
        # Returns AnimeListEntry NamedTuple — field order is locked during phased migration.
        # main.py consumers may still use item[N] index access (backward compatible).
        # Remove len(item) > N guards in main.py once all call sites use named access.
        
        output = []
        for row in results:
            # We use anilist_id or mal_id as the "anime_id" index [1] for the frontend
            aid = row.anilist_id or row.mal_id
            
            # genres is a JSON list in DB, legacy expected comma-separated string
            genres_str = ""
            if row.genres and isinstance(row.genres, list):
                genres_str = ", ".join([g.get('name', '') for g in row.genres])
            elif isinstance(row.genres, str):
                genres_str = row.genres

            # Phase 6: computed display title honouring user preference
            display_title = get_display_title(
                row.title_english,
                row.title_romaji,
                row.title_native,
                pref
            ) or row.title_romaji or ""

            resolved_series = (
                row.user_series_name.strip()
                if isinstance(row.user_series_name, str) and row.user_series_name.strip()
                else row.anime_series_name
            )

            output.append(AnimeListEntry(
                username=row.user_id,
                anime_id=aid,
                title=display_title,
                image_url=row.image_url,
                status=row.status,
                score=row.score,
                episodes=row.episodes,
                genres=genres_str,
                review=row.review,
                progress=row.episodes_watched,
                seasons_json=row.seasons_json,
                coop_friend_username=row.coop_friend_username,
                drop_reason=row.drop_reason,
                idMal=row.mal_id,
                custom_tags=row.custom_tags,
                private_notes=row.private_notes,
                score_story=row.score_story,
                score_art=row.score_art,
                score_sound=row.score_sound,
                series_name=resolved_series,
                season_year=row.season_year,
                anilist_id=row.anilist_id,
            ))
        return output



def update_seasons_json(
    username,
    anime_id=None,
    seasons_json=None,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
):
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if anime_uuid:
            session.query(UserAnimeList).filter(
                func.lower(UserAnimeList.user_id) == func.lower(username),
                UserAnimeList.anime_id == anime_uuid,
            ).update({"seasons_json": seasons_json})
            session.commit()


def log_watch_history(
    username,
    anime_id=None,
    episode=0,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
):
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if anime_uuid:
            new_entry = WatchHistory(username=username, anime_id=anime_uuid, episode_num=episode)
            session.add(new_entry)
            session.commit()


def update_review(
    username,
    anime_id=None,
    review: str = "",
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> bool:
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            return False
        session.query(UserAnimeList).filter(
            func.lower(UserAnimeList.user_id) == func.lower(username),
            UserAnimeList.anime_id == anime_uuid,
        ).update({"review": review})
        session.commit()
        return True


def delete_anime_from_db(
    username,
    anime_id=None,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> bool:
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            return False
        session.query(UserAnimeList).filter(
            func.lower(UserAnimeList.user_id) == func.lower(username),
            UserAnimeList.anime_id == anime_uuid,
        ).delete()
        session.commit()
        return True


def purge_user_data(username, session: Optional[Session] = None):
    """Irreversible operation: wipes all collection and history for a user."""
    if session is not None:
        session.query(UserAnimeList).filter(func.lower(UserAnimeList.user_id) == func.lower(username)).delete(synchronize_session=False)
        session.query(WatchHistory).filter(func.lower(WatchHistory.username) == func.lower(username)).delete(synchronize_session=False)
        return
    with get_db() as own_session:
        own_session.query(UserAnimeList).filter(func.lower(UserAnimeList.user_id) == func.lower(username)).delete(synchronize_session=False)
        own_session.query(WatchHistory).filter(func.lower(WatchHistory.username) == func.lower(username)).delete(synchronize_session=False)
        own_session.commit()


def set_series_name(
    username,
    anime_id=None,
    series_name=None,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> bool:
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            return False
        normalized = series_name.strip() if isinstance(series_name, str) and series_name.strip() else None
        session.query(UserAnimeList).filter(
            func.lower(UserAnimeList.user_id) == func.lower(username),
            UserAnimeList.anime_id == anime_uuid,
        ).update({"series_name": normalized})
        session.commit()
        return True


_UNSET = object()


def update_custom_fields(
    username,
    anime_id=None,
    custom_tags: Any = _UNSET,
    private_notes: Any = _UNSET,
    score_story: Any = _UNSET,
    score_art: Any = _UNSET,
    score_sound: Any = _UNSET,
    *,
    anilist_id: Optional[int] = None,
    mal_id: Optional[int] = None,
) -> bool:
    with get_db() as session:
        anime_uuid = resolve_anime_uuid(session, anime_id, anilist_id=anilist_id, mal_id=mal_id)
        if not anime_uuid:
            return False
        update_values: dict[str, Any] = {}
        if custom_tags is not _UNSET:
            update_values["custom_tags"] = custom_tags
        if private_notes is not _UNSET:
            update_values["private_notes"] = private_notes
        if score_story is not _UNSET:
            update_values["score_story"] = score_story
        if score_art is not _UNSET:
            update_values["score_art"] = score_art
        if score_sound is not _UNSET:
            update_values["score_sound"] = score_sound

        if update_values:
            session.query(UserAnimeList).filter(
                func.lower(UserAnimeList.user_id) == func.lower(username),
                UserAnimeList.anime_id == anime_uuid,
            ).update(update_values)
            session.commit()
        return True


def audit_cross_linked_anime_ids(session: Session) -> dict:
    """Inspect existing `anime` rows for cross-linked or unidentifiable IDs."""
    mirrored = session.execute(
        text(
            """
            SELECT a.id::text, a.anilist_id, a.mal_id, a.title_romaji, m.anilist_id AS mapped_anilist_id
            FROM anime a
            LEFT JOIN id_mapping m ON m.mal_id = a.mal_id
            WHERE a.anilist_id IS NOT NULL
              AND a.mal_id IS NOT NULL
              AND a.anilist_id = a.mal_id
            """
        )
    ).fetchall()

    mapping_mismatches = session.execute(
        text(
            """
            SELECT a.id::text, a.anilist_id, a.mal_id, m.anilist_id AS expected_anilist_id, a.title_romaji
            FROM anime a
            JOIN id_mapping m ON m.mal_id = a.mal_id
            WHERE a.anilist_id IS NOT NULL
              AND m.anilist_id IS NOT NULL
              AND a.anilist_id <> m.anilist_id
            """
        )
    ).fetchall()

    cross_row_collisions = session.execute(
        text(
            """
            SELECT a1.id::text AS row1_id, a1.anilist_id, a1.title_romaji AS row1_title,
                   a2.id::text AS row2_id, a2.mal_id, a2.title_romaji AS row2_title
            FROM anime a1
            JOIN anime a2 ON a1.anilist_id = a2.mal_id
            WHERE a1.id <> a2.id
            """
        )
    ).fetchall()

    unidentifiable = session.execute(
        text("SELECT id::text, title_romaji FROM anime WHERE anilist_id IS NULL AND mal_id IS NULL")
    ).fetchall()

    return {
        "mirrored_ids": [dict(r._mapping) for r in mirrored],
        "mapping_mismatches": [dict(r._mapping) for r in mapping_mismatches],
        "cross_row_collisions": [dict(r._mapping) for r in cross_row_collisions],
        "unidentifiable_rows": [dict(r._mapping) for r in unidentifiable],
    }

def get_public_profile(username, viewer_username: Optional[str] = None):
    with get_db() as session:
        user = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        if not user:
            return None

        is_owner = bool(viewer_username and viewer_username.lower() == user.username.lower())
        profile_is_public = True if getattr(user, "is_public", True) is None else bool(user.is_public)
        list_is_public = True if getattr(user, "list_is_public", True) is None else bool(user.list_is_public)

        if not profile_is_public and not is_owner:
            return None

        profile_payload = {
            'username': user.username,
            'banner_url': user.banner_url,
            'pfp_url': user.pfp_url,
            'theme_color': user.theme_color or '#ff0055',
            'atmosphere_url': user.atmosphere_url,
            'is_public': profile_is_public,
            'list_is_public': list_is_public,
            'profile_visibility': 'PUBLIC' if profile_is_public else 'PRIVATE',
            'list_visibility': 'PUBLIC' if list_is_public else 'PRIVATE',
        }

        if not list_is_public and not is_owner:
            profile_payload.update({
                'total_titles': 0,
                'completed': 0,
                'watching': 0,
                'on_hold': 0,
                'dropped': 0,
                'total_episodes': 0,
                'days_watched': 0,
                'avg_score': 0,
                'top_genres': [],
                'completed_shows': [],
            })
            return profile_payload

        items = session.query(UserAnimeList, Anime).join(Anime, UserAnimeList.anime_id == Anime.id).filter(func.lower(UserAnimeList.user_id) == func.lower(user.username)).all()
        total = len(items)
        completed  = sum(1 for ul, a in items if ul.status == 'Completed')
        watching   = sum(1 for ul, a in items if ul.status == 'Watching')
        on_hold    = sum(1 for ul, a in items if ul.status == 'On Hold')
        dropped    = sum(1 for ul, a in items if ul.status == 'Dropped')
        scored = [ul.score for ul, a in items if ul.score and ul.score > 0]
        avg_score = round(sum(scored) / len(scored), 1) if scored else 0

        genre_counts = {}
        for ul, a in items:
            if a.genres and isinstance(a.genres, list):
                for g in a.genres:
                    name = g.get('name', '').strip()
                    if name: genre_counts[name] = genre_counts.get(name, 0) + 1

        top_genres = sorted(genre_counts.items(), key=lambda x: x[1], reverse=True)[:5]
        completed_shows = [{'anime_id': a.anilist_id or a.mal_id, 'title': a.title_romaji, 'image_url': a.image_url, 'score': ul.score} for ul, a in items if ul.status == 'Completed'][:24]

        total_episodes = sum(ul.episodes_watched or 0 for ul, a in items)
        days_watched = round((total_episodes * 23) / (60 * 24), 1) # Assuming 23 mins avg

        profile_payload.update({
            'total_titles': total,
            'completed':    completed,
            'watching':     watching,
            'on_hold':      on_hold,
            'dropped':      dropped,
            'total_episodes': total_episodes,
            'days_watched': days_watched,
            'avg_score': avg_score,
            'top_genres': [{'name': k, 'count': v} for k, v in top_genres],
            'completed_shows': completed_shows,
        })
        return profile_payload


import re as _re

_SAFE_UPLOAD_FILENAME_RE = _re.compile(r"^[A-Za-z0-9._-]+$")


def get_upload_dir() -> str:
    backend_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.getenv("UPLOAD_DIR") or os.path.join(backend_dir, "uploads"))


def record_uploaded_file(filename: str, owner_username: str) -> None:
    with get_db() as session:
        session.add(UploadedFile(filename=filename, owner_username=owner_username))
        session.commit()


def is_upload_owned_by(filename: str, owner_username: str) -> bool:
    if not filename or not _SAFE_UPLOAD_FILENAME_RE.fullmatch(filename):
        return False
    with get_db() as session:
        row = session.query(UploadedFile.filename).filter(
            UploadedFile.filename == filename,
            func.lower(UploadedFile.owner_username) == func.lower(owner_username),
        ).first()
        return row is not None


def _extract_owned_upload_filename(url: Optional[str]) -> Optional[str]:
    if not url or not isinstance(url, str) or not url.startswith("/uploads/"):
        return None
    filename = url[len("/uploads/"):]
    if not _SAFE_UPLOAD_FILENAME_RE.fullmatch(filename):
        return None
    return filename


def _cleanup_owned_upload_if_unreferenced(session: Session, old_url: Optional[str], owner_username: str) -> None:
    filename = _extract_owned_upload_filename(old_url)
    if not filename:
        return

    owned = session.query(UploadedFile).filter(
        UploadedFile.filename == filename,
        func.lower(UploadedFile.owner_username) == func.lower(owner_username),
    ).first()
    if not owned:
        return

    canonical_url = f"/uploads/{filename}"
    still_referenced = session.query(User.username).filter(
        or_(
            User.banner_url == canonical_url,
            User.pfp_url == canonical_url,
            User.atmosphere_url == canonical_url,
            User.theme_url == canonical_url,
        )
    ).first()
    if still_referenced:
        return

    session.delete(owned)
    file_path = os.path.join(get_upload_dir(), filename)
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
    except Exception as e:
        sentry_sdk.capture_exception(e)


def update_user_profile(
    username,
    banner_url=None,
    pfp_url=None,
    theme_color=None,
    atmosphere_url=None,
    is_public: Optional[bool] = None,
    list_is_public: Optional[bool] = None,
):
    with get_db() as session:
        user = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        if not user:
            return
        old_banner = user.banner_url
        old_pfp = user.pfp_url
        old_atmosphere = user.atmosphere_url

        update_data: dict[str, Any] = {}
        if banner_url is not None: update_data["banner_url"] = banner_url if banner_url else None
        if pfp_url is not None: update_data["pfp_url"] = pfp_url if pfp_url else None
        if theme_color is not None: update_data["theme_color"] = theme_color if theme_color else '#ff0055'
        if atmosphere_url is not None: update_data["atmosphere_url"] = atmosphere_url if atmosphere_url else None
        if is_public is not None: update_data["is_public"] = bool(is_public)
        if list_is_public is not None: update_data["list_is_public"] = bool(list_is_public)
        
        if update_data:
            session.query(User).filter(User.username == user.username).update(update_data)
            session.commit()

            if banner_url is not None and old_banner and old_banner != (banner_url or None):
                _cleanup_owned_upload_if_unreferenced(session, old_banner, user.username)
            if pfp_url is not None and old_pfp and old_pfp != (pfp_url or None):
                _cleanup_owned_upload_if_unreferenced(session, old_pfp, user.username)
            if atmosphere_url is not None and old_atmosphere and old_atmosphere != (atmosphere_url or None):
                _cleanup_owned_upload_if_unreferenced(session, old_atmosphere, user.username)
            session.commit()

def _merge_import_row(target: dict, incoming: dict) -> dict:
    """Merge duplicate import rows, letting later rows overwrite only fields they explicitly include."""
    for key, val in incoming.items():
        if val is not None or key not in target:
            target[key] = val
    return target


def _dedupe_import_items(data_list: list[dict]) -> tuple[list[dict], int]:
    """Deduplicate import items across anilist_id and mal_id spaces."""
    deduped: list[dict] = []
    by_anilist: dict[int, int] = {}
    by_mal: dict[int, int] = {}
    invalid_count = 0

    for raw in data_list:
        if not isinstance(raw, dict):
            invalid_count += 1
            continue
        item = dict(raw)
        anilist_id = item.get("anilist_id")
        mal_id = item.get("mal_id") if item.get("mal_id") is not None else item.get("idMal")
        if anilist_id is None and mal_id is None:
            invalid_count += 1
            continue

        item["anilist_id"] = anilist_id
        item["mal_id"] = mal_id

        idx = None
        if anilist_id is not None and anilist_id in by_anilist:
            idx = by_anilist[anilist_id]
        elif mal_id is not None and mal_id in by_mal:
            idx = by_mal[mal_id]

        if idx is not None:
            merged = _merge_import_row(deduped[idx], item)
            if merged.get("anilist_id") is not None:
                by_anilist[merged["anilist_id"]] = idx
            if merged.get("mal_id") is not None:
                by_mal[merged["mal_id"]] = idx
        else:
            idx = len(deduped)
            deduped.append(item)
            if anilist_id is not None:
                by_anilist[anilist_id] = idx
            if mal_id is not None:
                by_mal[mal_id] = idx

    return deduped, invalid_count


def batch_import_anime(username, data_list):
    stats = {"inserted": 0, "updated": 0, "failed": 0}
    with get_db() as session:
        if not data_list:
            return stats

        from utils.title_utils import compute_sort_title

        user_row = session.query(User.username).filter(func.lower(User.username) == func.lower(username)).first()
        canonical_user = user_row[0] if user_row else username

        deduped_items, invalid_count = _dedupe_import_items(data_list)
        stats["failed"] += invalid_count

        # Pre-resolve missing anilist_id from local id_mapping / batch resolver for MAL-only items
        mal_ids_to_resolve = [
            item["mal_id"]
            for item in deduped_items
            if item.get("mal_id") is not None and item.get("anilist_id") is None
        ]
        anilist_id_map: dict[int, int] = {}
        if mal_ids_to_resolve:
            try:
                from services.id_mapping_service import batch_resolve_ids
                anilist_id_map.update(batch_resolve_ids(mal_ids_to_resolve))
            except Exception as _e:
                import logging
                logging.getLogger(__name__).warning(
                    "batch_import_anime: id_mapping_service unavailable (%s). Proceeding without pre-resolution.", _e
                )

        optional_user_fields = (
            "review",
            "seasons_json",
            "coop_friend_username",
            "drop_reason",
            "custom_tags",
            "private_notes",
            "score_story",
            "score_art",
            "score_sound",
            "series_name",
        )

        for item in deduped_items:
            mal_id = item.get("mal_id")
            anilist_id = item.get("anilist_id") or (anilist_id_map.get(mal_id) if mal_id is not None else None)

            if mal_id is not None and anilist_id is not None:
                try:
                    from services.id_mapping_service import _upsert_mapping
                    with session.begin_nested():
                        _upsert_mapping(
                            session,
                            mal_id,
                            anilist_id,
                            "verified",
                            item.get("title_romaji") or item.get("title"),
                            commit=False,
                        )
                except Exception as map_exc:
                    import logging
                    logging.getLogger(__name__).warning("batch_import_anime optional id_mapping upsert skipped: %s", map_exc)

            try:
                with session.begin_nested():
                    anime = _find_anime_by_ids(session, anilist_id=anilist_id, mal_id=mal_id)

                    title_english_val = item.get("title_english") or item.get("title")
                    title_romaji_val = item.get("title_romaji") or item.get("title")
                    title_native_val = item.get("title_native")
                    title_sort_val = compute_sort_title(title_english_val or title_romaji_val or "") if (title_english_val or title_romaji_val) else None
                    episodes_val = item.get("episodes")

                    if not anime:
                        genres_val = item.get("genres")
                        if isinstance(genres_val, str):
                            genres_val = [{"name": g.strip()} for g in genres_val.split(",") if g.strip()]

                        candidate = Anime(
                            id=uuid.uuid4(),
                            mal_id=mal_id,
                            anilist_id=anilist_id,
                            title_english=title_english_val,
                            title_romaji=title_romaji_val,
                            title_native=title_native_val,
                            title_sort=title_sort_val,
                            image_url=item.get("image_url") or None,
                            episodes=episodes_val if episodes_val is not None else 0,
                            format=item.get("format"),
                            season_year=item.get("season_year"),
                            genres=genres_val,
                            series_name=item.get("series_name"),
                            status="FINISHED",
                        )
                        try:
                            with session.begin_nested():
                                session.add(candidate)
                                session.flush()
                            anime = candidate
                        except IntegrityError:
                            anime = _find_anime_by_ids(session, anilist_id=anilist_id, mal_id=mal_id)
                            if not anime and anilist_id is not None and mal_id is not None:
                                # One ID collided; try inserting with only the non-colliding lookup or re-fetch
                                anime = _find_anime_by_ids(session, anilist_id=anilist_id, mal_id=None) or _find_anime_by_ids(session, anilist_id=None, mal_id=mal_id)
                            if not anime:
                                raise
                    else:
                        if anime.title_english is None and title_english_val:
                            anime.title_english = title_english_val
                        if anime.title_romaji is None and title_romaji_val:
                            anime.title_romaji = title_romaji_val
                        if anime.title_native is None and title_native_val:
                            anime.title_native = title_native_val
                        if anime.title_sort is None and title_sort_val:
                            anime.title_sort = title_sort_val
                        if not anime.image_url and item.get("image_url"):
                            anime.image_url = item["image_url"]
                        if anime.format is None and item.get("format"):
                            anime.format = item["format"]
                        if anime.season_year is None and item.get("season_year") is not None:
                            anime.season_year = item["season_year"]
                        if episodes_val is not None and (anime.episodes is None or episodes_val > anime.episodes):
                            anime.episodes = episodes_val
                        if anime.anilist_id is None and anilist_id is not None:
                            if not session.query(Anime.id).filter(Anime.anilist_id == anilist_id).first():
                                anime.anilist_id = anilist_id
                        if anime.mal_id is None and mal_id is not None:
                            if not session.query(Anime.id).filter(Anime.mal_id == mal_id).first():
                                anime.mal_id = mal_id
                        session.flush()

                    # Build partial upsert for UserAnimeList — only update fields present in item
                    insert_vals: dict[str, Any] = {
                        "id": uuid.uuid4(),
                        "user_id": canonical_user,
                        "anime_id": anime.id,
                        "status": item.get("status") if item.get("status") is not None else "Plan to Watch",
                        "score": item.get("score") if item.get("score") is not None else 0.0,
                        "episodes_watched": (
                            item["progress"]
                            if item.get("progress") is not None
                            else (item["episodes_watched"] if item.get("episodes_watched") is not None else 0)
                        ),
                    }
                    update_set: dict[str, Any] = {}
                    if item.get("status") is not None:
                        update_set["status"] = item["status"]
                    if item.get("score") is not None:
                        update_set["score"] = item["score"]
                    prog_val = item.get("progress") if "progress" in item else item.get("episodes_watched")
                    if prog_val is not None:
                        insert_vals["episodes_watched"] = prog_val
                        update_set["episodes_watched"] = prog_val

                    for field in optional_user_fields:
                        if field in item and item[field] is not None:
                            val = item[field]
                            if field == "seasons_json" and not isinstance(val, str):
                                val = json.dumps(val)
                            insert_vals[field] = val
                            update_set[field] = val

                    if update_set:
                        stmt = (
                            pg_insert(UserAnimeList)
                            .values(**insert_vals)
                            .on_conflict_do_update(
                                constraint="uq_user_anime_list_user_id_anime_id",
                                set_=update_set,
                            )
                            .returning(text("(xmax = 0)"))
                        )
                        is_insert = session.execute(stmt).scalar()
                        if is_insert:
                            stats["inserted"] += 1
                        else:
                            stats["updated"] += 1
                    else:
                        stmt = (
                            pg_insert(UserAnimeList)
                            .values(**insert_vals)
                            .on_conflict_do_nothing(
                                constraint="uq_user_anime_list_user_id_anime_id",
                            )
                            .returning(UserAnimeList.id)
                        )
                        inserted_id = session.execute(stmt).scalar()
                        if inserted_id is not None:
                            stats["inserted"] += 1
                        else:
                            stats["updated"] += 1
            except Exception as row_exc:
                import logging
                logging.getLogger(__name__).warning("batch_import_anime row failed (%s): %s", item.get("mal_id") or item.get("anilist_id"), row_exc)
                stats["failed"] += 1

        session.commit()
    return stats

def delete_user_account(username):
    """Total deletion of user identity and all associated data in one DB transaction."""
    files_to_remove: list[str] = []
    with get_db() as session:
        user = session.query(User).filter(func.lower(User.username) == func.lower(username)).first()
        owned_uploads = session.query(UploadedFile).filter(
            func.lower(UploadedFile.owner_username) == func.lower(username)
        ).all()
        owned_filenames = {u.filename for u in owned_uploads}
        candidate_urls = {f"/uploads/{u.filename}" for u in owned_uploads}
        if user:
            for url in (user.banner_url, user.pfp_url, user.atmosphere_url, user.theme_url):
                if url and url.startswith("/uploads/"):
                    candidate_urls.add(url)

        # 1. Wipe Collection & History inside the SAME transaction
        purge_user_data(username, session=session)

        # 2. Delete the User record itself (cascades uploaded_files)
        session.query(User).filter(func.lower(User.username) == func.lower(username)).delete(synchronize_session=False)
        session.flush()

        # 3. Collect unreferenced owned files to remove after DB commit succeeds
        for url in candidate_urls:
            filename = _extract_owned_upload_filename(url)
            if not filename or filename not in owned_filenames:
                continue
            still_referenced = session.query(User.username).filter(
                or_(
                    User.banner_url == url,
                    User.pfp_url == url,
                    User.atmosphere_url == url,
                    User.theme_url == url,
                )
            ).first()
            if not still_referenced:
                files_to_remove.append(os.path.join(get_upload_dir(), filename))

        session.commit()

    for file_path in files_to_remove:
        try:
            if os.path.exists(file_path):
                os.remove(file_path)
        except Exception as e:
            sentry_sdk.capture_exception(e)
