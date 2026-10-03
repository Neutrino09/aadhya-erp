"""login_attempts.device_hash: browsers that logged in before skip the name-wide lock

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("login_attempts") as batch:
        batch.add_column(sa.Column("device_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_login_attempts_user_device", "login_attempts", ["username_key", "device_hash"])


def downgrade() -> None:
    op.drop_index("ix_login_attempts_user_device", table_name="login_attempts")
    with op.batch_alter_table("login_attempts") as batch:
        batch.drop_column("device_hash")
