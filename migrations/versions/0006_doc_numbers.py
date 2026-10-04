"""gap-free document numbers: doc_counters, production_orders.doc_no, sales.doc_no

Until now PRD-/SAL- numbers were the row ids. On PostgreSQL a sequence never gives a value back, so a
save that failed after its INSERT left a gap. From now on the number comes from doc_counters, raised
in the same transaction. Existing documents keep their numbers (doc_no = id).

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

DOCS = (("PRD", "production_orders"), ("SAL", "sales"))


def upgrade() -> None:
    op.create_table(
        "doc_counters",
        sa.Column("name", sa.String(length=20), nullable=False),
        sa.Column("last_value", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )
    for name, table in DOCS:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("doc_no", sa.Integer(), nullable=True))
        op.execute(f"UPDATE {table} SET doc_no = id")  # existing documents keep the number they already show
        with op.batch_alter_table(table) as batch:
            batch.alter_column("doc_no", existing_type=sa.Integer(), nullable=False)
            batch.create_unique_constraint(f"uq_{table}_doc_no", ["doc_no"])
        op.execute(f"INSERT INTO doc_counters (name, last_value) SELECT '{name}', COALESCE(MAX(doc_no), 0) FROM {table}")


def downgrade() -> None:
    for _name, table in DOCS:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"uq_{table}_doc_no", type_="unique")
            batch.drop_column("doc_no")
    op.drop_table("doc_counters")
