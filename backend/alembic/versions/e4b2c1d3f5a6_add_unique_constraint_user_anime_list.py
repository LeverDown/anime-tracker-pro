"""add unique constraint user anime list

Revision ID: e4b2c1d3f5a6
Revises: 07e339fcd389
Create Date: 2026-06-17 15:52:05.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4b2c1d3f5a6'
down_revision: Union[str, Sequence[str], None] = '07e339fcd389'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Step 1: Clean the house.
    # Deduplicate existing rows keeping the most recently inserted physical row (ctid DESC).
    # ctid is PostgreSQL's physical row identifier — safe to use when no timestamp column exists.
    op.execute("""
        DELETE FROM user_anime_list
        WHERE id IN (
            SELECT id FROM (
                SELECT id,
                       ROW_NUMBER() OVER (
                           PARTITION BY user_id, anime_id
                           ORDER BY ctid DESC
                       ) AS row_num
                FROM user_anime_list
            ) duplicates
            WHERE row_num > 1
        )
    """)

    # Step 2: Lock the door.
    # Enforce at the DB level what the application should have enforced all along.
    op.create_unique_constraint(
        'uq_user_anime_list_user_id_anime_id',
        'user_anime_list',
        ['user_id', 'anime_id']
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(
        'uq_user_anime_list_user_id_anime_id',
        'user_anime_list',
        type_='unique'
    )
