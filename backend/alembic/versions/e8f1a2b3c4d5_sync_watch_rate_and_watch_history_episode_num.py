"""sync_watch_rate_and_watch_history_episode_num

Revision ID: e8f1a2b3c4d5
Revises: d76902ef88c7
Create Date: 2026-12-29 14:15:00.000000

Reconciles missing model columns between historical Alembic migrations and
database.py so a brand-new empty database upgrades cleanly to full parity:
  - users.watch_rate_per_day (Integer, default 3)
  - watch_history.episode_num (renamed from legacy watch_history.episode)
"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e8f1a2b3c4d5'
down_revision: Union[str, Sequence[str], None] = 'd76902ef88c7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE users "
        "ADD COLUMN IF NOT EXISTS watch_rate_per_day INTEGER DEFAULT 3"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'watch_history' AND column_name = 'episode'
            ) AND NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'watch_history' AND column_name = 'episode_num'
            ) THEN
                ALTER TABLE watch_history RENAME COLUMN episode TO episode_num;
            ELSIF NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'watch_history' AND column_name = 'episode_num'
            ) THEN
                ALTER TABLE watch_history ADD COLUMN episode_num INTEGER;
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'watch_history' AND column_name = 'episode_num'
            ) AND NOT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'watch_history' AND column_name = 'episode'
            ) THEN
                ALTER TABLE watch_history RENAME COLUMN episode_num TO episode;
            END IF;
        END $$;
        """
    )
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS watch_rate_per_day")
