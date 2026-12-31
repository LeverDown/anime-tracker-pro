"""scripts/audit_anime_ids.py — Audit existing `anime` rows for cross-linked IDs.

Usage:
    python -m scripts.audit_anime_ids
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from database import audit_cross_linked_anime_ids, get_db


def main() -> int:
    with get_db() as session:
        report = audit_cross_linked_anime_ids(session)

    print(json.dumps(report, indent=2))
    total_issues = sum(len(v) for v in report.values())
    print(f"Total flagged rows: {total_issues}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
