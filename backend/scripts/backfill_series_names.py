"""
scripts/backfill_series_names.py — One-off resumable backfill for series_name

Run this ONCE before the frontend regex-engine cutover to populate series_name
on every anime row in the canonical `anime` table.

Usage:
    python -m scripts.backfill_series_names [--dry-run] [--batch-size 50]

Design:
    - Iterates over the canonical anime table (NOT per user-list-entry).
    - Skips rows where series_name IS NOT NULL (resumable).
    - Uses the existing Redis-backed anilist_limiter to avoid competing
      with live user syncs for rate budget.
    - Per-franchise failures log and skip — the run never aborts.
    - Back-propagation is a single bulk UPDATE per chain (no N-commits loop).
    - Dry-run mode prints what would change without writing anything.
"""

import argparse
import asyncio
import logging
import sys
import os

# Ensure backend root is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import get_db, Anime
from core.series_grouper import derive_series_name, backpropagate_series_name, _walk_chain
from anilist import fetch_anilist_relations
from utils.cache_manager import cache
from sqlalchemy import text

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_series_names")


async def run_backfill(dry_run: bool = False, batch_size: int = 50):
    logger.info(f"=== Starting backfill (dry_run={dry_run}, batch_size={batch_size}) ===")

    with get_db() as session:
        # Only process anime without a series_name already set (resumability).
        rows = session.execute(
            text("SELECT id, mal_id, anilist_id, title_english, title_romaji FROM anime WHERE series_name IS NULL ORDER BY id")
        ).fetchall()

    logger.info(f"Found {len(rows)} anime rows to process.")

    processed = 0
    skipped = 0
    updated = 0
    failures = []

    for i, row in enumerate(rows):
        mal_id = row.mal_id
        anilist_id = row.anilist_id
        title = row.title_english or row.title_romaji or f"(id={row.id})"

        if not mal_id:
            logger.debug(f"  [{i+1}] Skipping '{title}' — no mal_id, cannot walk relations.")
            skipped += 1
            continue

        logger.info(f"  [{i+1}/{len(rows)}] Processing '{title}' (mal_id={mal_id})")

        try:
            # 1. Check if ProviderCache or Redis already has relations for this mal_id.
            #    fetch_anilist_relations is Redis-cached at the 12h level — mining
            #    existing payloads avoids fresh API calls for most entries.
            series_name = await derive_series_name(mal_id, title)

            if series_name is None:
                logger.debug(f"    → Standalone, skipping back-propagation.")
                skipped += 1
                processed += 1
                continue

            logger.info(f"    → Computed series_name: '{series_name}'")

            # 2. Walk the full chain to find all DB members for back-propagation.
            visited: set[int] = set()
            chain_nodes = await _walk_chain(mal_id, visited)
            chain_mal_ids = [mal_id] + [n["mal_id"] for n in chain_nodes if n.get("mal_id")]

            if dry_run:
                logger.info(f"    [DRY-RUN] Would update {len(chain_mal_ids)} anime rows with series_name='{series_name}'")
                processed += 1
                updated += len(chain_mal_ids)
                continue

            # 3. Back-propagate in a single bulk transaction.
            with get_db() as session:
                rows_written = backpropagate_series_name(session, chain_mal_ids, series_name)
                session.commit()

            logger.info(f"    → Updated {rows_written} rows in DB.")
            updated += rows_written
            processed += 1

            # Commit in batches to avoid long-running transactions.
            if processed % batch_size == 0:
                logger.info(f"  --- Batch checkpoint: {processed}/{len(rows)} done, {updated} rows updated ---")

        except Exception as exc:
            # Log and skip — never abort the full run.
            logger.error(f"  [FAILURE] '{title}' (mal_id={mal_id}): {exc}")
            failures.append({"mal_id": mal_id, "title": title, "error": str(exc)})
            skipped += 1
            continue

    logger.info("=== Backfill complete ===")
    logger.info(f"Processed: {processed} | Updated rows: {updated} | Skipped/failed: {skipped}")
    if failures:
        logger.warning(f"{len(failures)} entries failed:")
        for f in failures:
            logger.warning(f"  mal_id={f['mal_id']} '{f['title']}': {f['error']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill series_name on anime table.")
    parser.add_argument("--dry-run", action="store_true", help="Print changes without writing to DB.")
    parser.add_argument("--batch-size", type=int, default=50, help="Log progress every N entries.")
    args = parser.parse_args()
    asyncio.run(run_backfill(dry_run=args.dry_run, batch_size=args.batch_size))
