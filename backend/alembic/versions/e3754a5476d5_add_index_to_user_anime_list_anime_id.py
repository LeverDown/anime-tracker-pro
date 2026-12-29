"""add_index_to_user_anime_list_anime_id

Revision ID: e3754a5476d5
Revises: f7a3b1c2d4e5
Create Date: 2026-06-18 14:19:23.632814

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e3754a5476d5'
down_revision: Union[str, Sequence[str], None] = 'f7a3b1c2d4e5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index('ix_user_anime_list_anime_id', 'user_anime_list', ['anime_id'], if_not_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_user_anime_list_anime_id', table_name='user_anime_list')
