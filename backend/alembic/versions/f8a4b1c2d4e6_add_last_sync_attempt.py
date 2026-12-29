"""add last_sync_attempt and functional indices

Revision ID: f8a4b1c2d4e6
Revises: e3754a5476d5
Create Date: 2026-06-18 14:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f8a4b1c2d4e6'
down_revision: Union[str, Sequence[str], None] = 'e3754a5476d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add last_sync_attempt column
    op.add_column('anime', sa.Column('last_sync_attempt', sa.DateTime(), nullable=True))
    
    # Partial index for fast missing metadata lookup
    op.execute(
        "CREATE INDEX ix_anime_missing_metadata "
        "ON anime (last_sync_attempt) "
        "WHERE image_url = '' OR image_url IS NULL"
    )

    # Functional composite index on user_anime_list for fast stats/backlog lookups
    op.execute(
        "CREATE INDEX ix_ual_user_status "
        "ON user_anime_list (LOWER(user_id), status)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_ual_user_status")
    op.execute("DROP INDEX IF EXISTS ix_anime_missing_metadata")
    op.drop_column('anime', 'last_sync_attempt')
