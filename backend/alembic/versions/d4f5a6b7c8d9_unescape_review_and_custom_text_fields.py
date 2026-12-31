"""unescape_review_and_custom_text_fields

Revision ID: d4f5a6b7c8d9
Revises: c3e4f5a6b7c8
Create Date: 2026-12-31 17:50:00.000000

Reverses legacy server-side html.escape() on review, custom_tags, and private_notes
so raw UTF-8 text is stored cleanly and escaped only at React render time.
"""
import html
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text


# revision identifiers, used by Alembic.
revision: str = 'd4f5a6b7c8d9'
down_revision: Union[str, Sequence[str], None] = 'c3e4f5a6b7c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _unescape_if_changed(val: str | None) -> tuple[str | None, bool]:
    if not isinstance(val, str) or "&" not in val:
        return val, False
    unescaped = html.unescape(val)
    return unescaped, (unescaped != val)


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        text(
            """
            SELECT id, review, custom_tags, private_notes
            FROM user_anime_list
            WHERE (review IS NOT NULL AND review LIKE '%&%')
               OR (custom_tags IS NOT NULL AND custom_tags LIKE '%&%')
               OR (private_notes IS NOT NULL AND private_notes LIKE '%&%')
            """
        )
    ).fetchall()

    for row in rows:
        new_review, ch1 = _unescape_if_changed(row.review)
        new_tags, ch2 = _unescape_if_changed(row.custom_tags)
        new_notes, ch3 = _unescape_if_changed(row.private_notes)
        if ch1 or ch2 or ch3:
            conn.execute(
                text(
                    """
                    UPDATE user_anime_list
                    SET review = :review,
                        custom_tags = :custom_tags,
                        private_notes = :private_notes
                    WHERE id = :id
                    """
                ),
                {
                    "id": row.id,
                    "review": new_review,
                    "custom_tags": new_tags,
                    "private_notes": new_notes,
                },
            )


def downgrade() -> None:
    # Cannot unambiguously re-escape historical plain-text ampersands/quotes.
    pass
