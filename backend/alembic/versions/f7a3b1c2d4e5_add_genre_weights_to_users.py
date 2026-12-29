"""Add genre_weights to users table

Revision ID: f7a3b1c2d4e5
Revises: e4b2c1d3f5a6
Create Date: 2026-06-17 16:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f7a3b1c2d4e5'
down_revision: Union[str, Sequence[str], None] = 'e4b2c1d3f5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'users',
        sa.Column('genre_weights', sa.JSON(), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('users', 'genre_weights')
