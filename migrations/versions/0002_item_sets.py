"""item sets ("Record a set": e.g. 1 LH + 1 RH hatrack per bus)

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-30
"""
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

T2_SET = ("T2-SET", "T2 hatrack set (LH + RH)", ("AS-60110", "AS-60111"))


def upgrade() -> None:
    op.create_table(
        "item_sets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("code_key", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_key"),
    )
    op.create_table(
        "item_set_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("set_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("qty", sa.Numeric(precision=18, scale=4), nullable=False),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"]),
        sa.ForeignKeyConstraint(["set_id"], ["item_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("set_id", "item_id", name="uq_item_set_line_item"),
    )
    with op.batch_alter_table("item_set_lines", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_item_set_lines_set_id"), ["set_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_item_set_lines_item_id"), ["item_id"], unique=False)

    with op.batch_alter_table("production_orders", schema=None) as batch_op:
        batch_op.add_column(sa.Column("set_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("set_count", sa.Numeric(precision=18, scale=4), nullable=True))
        batch_op.create_index(batch_op.f("ix_production_orders_set_id"), ["set_id"], unique=False)
        batch_op.create_foreign_key("fk_production_orders_set_id", "item_sets", ["set_id"], ["id"])

    # A database that already has the T2 items (loaded by an earlier version) gets the T2 set straight away.
    # A new database gets it from the starter data instead (app/seed.py).
    conn = op.get_bind()
    code, name, item_codes = T2_SET
    rows = conn.execute(
        sa.text(
            "SELECT p.part_no_key, i.id FROM items i JOIN parts p ON p.id = i.part_id WHERE p.part_no_key IN (:lh, :rh)"
        ),
        {"lh": item_codes[0], "rh": item_codes[1]},
    ).all()
    item_ids = {key: item_id for key, item_id in rows}
    if all(c in item_ids for c in item_codes):
        now = datetime.now(timezone.utc)
        item_sets = sa.table(
            "item_sets",
            sa.column("id", sa.Integer), sa.column("code", sa.String), sa.column("code_key", sa.String),
            sa.column("name", sa.String), sa.column("status", sa.String), sa.column("notes", sa.Text),
            sa.column("created_at", sa.DateTime(timezone=True)), sa.column("updated_at", sa.DateTime(timezone=True)),
        )
        conn.execute(item_sets.insert().values(
            code=code, code_key=code, name=name, status="Active",
            notes="One bus takes one LH and one RH hatrack.", created_at=now, updated_at=now,
        ))
        set_id = conn.execute(sa.text("SELECT id FROM item_sets WHERE code_key = :c"), {"c": code}).scalar_one()
        lines = sa.table("item_set_lines", sa.column("set_id", sa.Integer), sa.column("item_id", sa.Integer),
                         sa.column("qty", sa.Numeric(18, 4)))
        conn.execute(lines.insert(), [{"set_id": set_id, "item_id": item_ids[c], "qty": 1} for c in item_codes])


def downgrade() -> None:
    with op.batch_alter_table("production_orders", schema=None) as batch_op:
        batch_op.drop_constraint("fk_production_orders_set_id", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_production_orders_set_id"))
        batch_op.drop_column("set_count")
        batch_op.drop_column("set_id")
    with op.batch_alter_table("item_set_lines", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_item_set_lines_item_id"))
        batch_op.drop_index(batch_op.f("ix_item_set_lines_set_id"))
    op.drop_table("item_set_lines")
    op.drop_table("item_sets")
