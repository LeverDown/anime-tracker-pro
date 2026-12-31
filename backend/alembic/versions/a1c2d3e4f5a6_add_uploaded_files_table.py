"""add_uploaded_files_table

Revision ID: a1c2d3e4f5a6
Revises: f9b2c3d4e5f6
Create Date: 2026-12-31 12:38:00.000000

Tracks upload ownership in uploaded_files so profile/theme updates and
account deletion only remove files owned by the acting user.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a1c2d3e4f5a6'
down_revision: Union[str, Sequence[str], None] = 'f9b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS uploaded_files (
            filename VARCHAR NOT NULL PRIMARY KEY,
            owner_username VARCHAR NOT NULL REFERENCES users(username) ON DELETE CASCADE,
            created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_uploaded_files_owner_username "
        "ON uploaded_files (LOWER(owner_username))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_uploaded_files_owner_username")
    op.execute("DROP TABLE IF EXISTS uploaded_files")
