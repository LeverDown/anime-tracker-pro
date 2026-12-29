"""add_series_name_and_season_year_to_anime

Revision ID: d76902ef88c7
Revises: f8a4b1c2d4e6
Create Date: 2026-06-18 21:26:31.497313

Adds:
  - anime.series_name  (Text, nullable) — canonical franchise group key, graph-derived
  - anime.season_year  (Integer, nullable) — AniList seasonYear, used for stack ordering
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd76902ef88c7'
down_revision: Union[str, Sequence[str], None] = 'f8a4b1c2d4e6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('anime', sa.Column('series_name', sa.Text(), nullable=True))
    op.add_column('anime', sa.Column('season_year', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('anime', 'season_year')
    op.drop_column('anime', 'series_name')
