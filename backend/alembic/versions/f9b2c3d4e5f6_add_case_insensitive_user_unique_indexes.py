"""add_case_insensitive_user_unique_indexes

Revision ID: f9b2c3d4e5f6
Revises: e8f1a2b3c4d5
Create Date: 2026-12-31 12:15:00.000000

Preflights users table for case-insensitive duplicate usernames or emails,
reporting all duplicates for manual resolution before creating unique indexes
on LOWER(username) and LOWER(email).
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'f9b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'e8f1a2b3c4d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def check_case_insensitive_duplicates(connection) -> tuple[list, list]:
    """Return (duplicate_usernames, duplicate_emails) detected in users."""
    dup_usernames = connection.execute(
        text(
            """
            SELECT LOWER(username) AS norm_username,
                   ARRAY_AGG(username ORDER BY username) AS usernames
            FROM users
            GROUP BY LOWER(username)
            HAVING COUNT(*) > 1
            ORDER BY norm_username
            """
        )
    ).fetchall()

    dup_emails = connection.execute(
        text(
            """
            SELECT LOWER(email) AS norm_email,
                   ARRAY_AGG(username || ' <' || email || '>' ORDER BY username) AS accounts
            FROM users
            WHERE email IS NOT NULL
            GROUP BY LOWER(email)
            HAVING COUNT(*) > 1
            ORDER BY norm_email
            """
        )
    ).fetchall()

    return dup_usernames, dup_emails


def preflight_users_uniqueness(connection) -> None:
    """Abort migration with a detailed report if case-insensitive duplicates exist."""
    dup_usernames, dup_emails = check_case_insensitive_duplicates(connection)
    if not dup_usernames and not dup_emails:
        return

    lines = [
        "Preflight failed: duplicate case-insensitive user records must be resolved manually before creating unique indexes."
    ]
    if dup_usernames:
        lines.append("Duplicate LOWER(username) groups:")
        for row in dup_usernames:
            lines.append(f"  - '{row[0]}': {list(row[1])}")
    if dup_emails:
        lines.append("Duplicate LOWER(email) groups:")
        for row in dup_emails:
            lines.append(f"  - '{row[0]}': {list(row[1])}")

    report = "\n".join(lines)
    print(report)
    raise RuntimeError(report)


def upgrade() -> None:
    conn = op.get_bind()
    preflight_users_uniqueness(conn)

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_username_lower "
        "ON users (LOWER(username))"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email_lower "
        "ON users (LOWER(email)) WHERE email IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_users_email_lower")
    op.execute("DROP INDEX IF EXISTS ix_users_username_lower")
