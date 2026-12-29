"""
core/series_grouper.py — Graph-Based Franchise Series Name Engine

Derives a canonical `series_name` for an anime by walking AniList's
relation graph (PREQUEL/SEQUEL/PARENT) and finding the root of its franchise.

Design decisions:
  - Format filter: only mainline TV/TV_SHORT entries join a chain.
    OVA, SPECIAL, MOVIE are excluded to avoid asymmetric label noise.
  - Bidirectional: walks backward via PREQUEL/PARENT and forward via
    SEQUEL, so import order doesn't matter.
  - Cycle guard: visited set + max_depth cap (franchises rarely exceed 12).
  - LCS with sanity floor: falls back to the root title verbatim when the
    computed common prefix is too short to be meaningful.
  - Back-propagation: when a new name is established for a chain, all
    existing anime rows in that chain are bulk-updated in one transaction.
"""

import re
import logging
from typing import Optional

from sqlalchemy.orm import Session
from sqlalchemy import text

from anilist import fetch_anilist_relations
from utils.cache_manager import cache

logger = logging.getLogger(__name__)

# Only these AniList formats participate in sequential stacking.
STACKABLE_FORMATS = {"TV", "TV_SHORT"}

# Only these relation types indicate a sequential franchise link.
SEQUENTIAL_RELATIONS = {"PREQUEL", "SEQUEL", "PARENT"}

# Minimum character length for a computed LCS to be accepted.
LCS_MIN_LENGTH = 4

# Hard cap on recursion depth to guard against AniList graph loops.
MAX_DEPTH = 12


def _longest_common_prefix(a: str, b: str) -> str:
    """Return the longest common prefix of two strings (word-boundary-aware)."""
    a_words = a.split()
    b_words = b.split()
    common = []
    for wa, wb in zip(a_words, b_words):
        if wa == wb:
            common.append(wa)
        else:
            break
    return " ".join(common)


def _compute_canonical_name(titles: list[str]) -> str:
    """
    Compute the best canonical series name from a list of franchise titles.

    Uses the longest common prefix across all titles. If the result is shorter
    than LCS_MIN_LENGTH (i.e. degrades to "The" or "no"), falls back to the
    first (chronologically earliest) title verbatim.

    Args:
        titles: list of franchise title strings, earliest-first.

    Returns:
        A canonical series name string.
    """
    if not titles:
        return ""
    if len(titles) == 1:
        return titles[0]

    prefix = titles[0].upper()
    for t in titles[1:]:
        prefix = _longest_common_prefix(prefix, t.upper())

    # Strip trailing noise (articles, punctuation)
    prefix = re.sub(r"[:\-?!.\s'\"]+$", "", prefix).strip()

    if len(prefix) < LCS_MIN_LENGTH:
        # LCS degraded to something trivial — use the earliest title verbatim
        return titles[0]

    # Return in Title Case
    return prefix.title()


async def _walk_chain(
    seed_mal_id: int,
    visited: set[int],
    depth: int = 0,
) -> list[dict]:
    """
    Recursively walk the AniList relation graph from a seed MAL ID.

    Returns a flat list of dicts representing every sequential, stackable node
    found in the franchise graph reachable from the seed. Each dict has:
        { "mal_id": int, "title": str }

    Args:
        seed_mal_id: MAL ID of the starting anime.
        visited:     Mutable set of already-visited MAL IDs (cycle guard).
        depth:       Current recursion depth (depth guard).

    Returns:
        List of franchise member dicts.
    """
    if depth > MAX_DEPTH or seed_mal_id in visited:
        return []

    visited.add(seed_mal_id)

    try:
        edges = await fetch_anilist_relations(seed_mal_id)  # Redis-cached, 12h TTL
    except Exception as exc:
        logger.warning(f"[series_grouper] fetch_anilist_relations({seed_mal_id}) failed: {exc}")
        return []

    members = []
    for edge in edges:
        relation = edge.get("relation", "")
        node_format = (edge.get("format") or "").upper()
        node_mal_id = edge.get("idMal")

        if relation not in SEQUENTIAL_RELATIONS:
            continue
        if node_format not in STACKABLE_FORMATS:
            continue
        if not node_mal_id or node_mal_id in visited:
            continue

        title = edge.get("title_english") or edge.get("title_romaji") or ""
        members.append({"mal_id": node_mal_id, "title": title})
        members.extend(await _walk_chain(node_mal_id, visited, depth + 1))

    return members


async def derive_series_name(mal_id: int, seed_title: str = "") -> Optional[str]:
    """
    Public API: derive the canonical series_name for an anime by MAL ID.

    Walks the AniList relation graph bidirectionally (through PREQUEL, SEQUEL,
    PARENT edges), filters to TV/TV_SHORT only, and returns the best common
    name for the franchise. If the anime is a standalone (no stackable
    relations), returns None.

    Args:
        mal_id: MAL ID of the anime to resolve.
        seed_title: Original title of the anime (for canonical prefixing).

    Returns:
        Canonical series name string, or None for standalones.
    """
    redis_key = f"series_name:{mal_id}"
    cached = await cache.get(redis_key)
    if cached is not None:
        return cached if cached != "__STANDALONE__" else None

    visited: set[int] = set()
    chain = [{"mal_id": mal_id, "title": seed_title}]  # seed
    chain.extend(await _walk_chain(mal_id, visited))

    if len(chain) <= 1:
        # No stackable relations found — standalone
        await cache.set(redis_key, "__STANDALONE__", ttl=86400)  # 24h
        return None

    all_titles = [m["title"] for m in chain if m.get("title")]
    canonical = _compute_canonical_name(all_titles)

    if not canonical:
        await cache.set(redis_key, "__STANDALONE__", ttl=86400)
        return None

    await cache.set(redis_key, canonical, ttl=86400)  # 24h TTL
    return canonical


def backpropagate_series_name(
    session: Session,
    chain_mal_ids: list[int],
    series_name: str,
) -> int:
    """
    Bulk-update series_name for all anime in a chain within a single transaction.

    This avoids the N-commits-in-a-loop anti-pattern: one UPDATE...WHERE IN.

    Args:
        session:      Active SQLAlchemy session (caller owns commit).
        chain_mal_ids: MAL IDs of all franchise members in this chain.
        series_name:  The canonical name to write.

    Returns:
        Number of rows updated.
    """
    if not chain_mal_ids or not series_name:
        return 0

    result = session.execute(
        text("""
            UPDATE anime
               SET series_name = :series_name
             WHERE mal_id = ANY(:ids)
               AND (series_name IS NULL OR series_name != :series_name)
        """),
        {"series_name": series_name, "ids": chain_mal_ids},
    )
    return result.rowcount
