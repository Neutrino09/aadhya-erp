"""reorder: where each part comes from, its delivery time, the monthly plan per set, app settings

parts.source and parts.lead_days (delivery days after ordering), item_sets.monthly_plan (sets a month)
and app_settings (one value per key; the first one is the safety margin for suggested stock levels:
7 days, decided by Aadish on 6 Oct 2026).

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-06
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("parts") as batch:
        batch.add_column(sa.Column("source", sa.String(length=40), nullable=False, server_default=""))
        batch.add_column(sa.Column("lead_days", sa.Integer(), nullable=True))
    with op.batch_alter_table("item_sets") as batch:
        batch.add_column(sa.Column("monthly_plan", sa.Numeric(18, 4), nullable=False, server_default="0"))
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", sa.String(length=200), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.execute("INSERT INTO app_settings (key, value) VALUES ('reorder_safety_days', '7')")


def downgrade() -> None:
    op.drop_table("app_settings")
    with op.batch_alter_table("item_sets") as batch:
        batch.drop_column("monthly_plan")
    with op.batch_alter_table("parts") as batch:
        batch.drop_column("lead_days")
        batch.drop_column("source")
