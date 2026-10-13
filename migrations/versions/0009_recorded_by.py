"""production_orders.recorded_by: who recorded each production run (for the printed production history)

The name is kept as it was at the time (a later rename of the user does not change old history). Runs recorded before this
migration keep an empty name. Nothing else changes.

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("production_orders") as batch:
        batch.add_column(sa.Column("recorded_by", sa.String(length=120), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("production_orders") as batch:
        batch.drop_column("recorded_by")
