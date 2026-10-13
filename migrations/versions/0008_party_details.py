"""party details: GSTIN, PAN, state, MSME, address, payment terms and bank details

All new columns are empty for existing parties (server defaults), so nothing has to be filled in to upgrade. One GSTIN
can belong to only one party (a partial unique index: empty GSTINs are not compared).

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-13
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TEXT_COLUMNS = (
    ("gstin", 15), ("pan", 10), ("state_code", 2), ("msme_category", 10), ("udyam_no", 25), ("city", 80),
    ("pincode", 6), ("payment_terms", 200), ("bank_account_name", 120), ("bank_name", 120),
    ("bank_account_no", 18), ("bank_ifsc", 11), ("bank_branch", 120),
)


def upgrade() -> None:
    with op.batch_alter_table("parties") as batch:
        for name, length in TEXT_COLUMNS:
            batch.add_column(sa.Column(name, sa.String(length=length), nullable=False, server_default=""))
        batch.add_column(sa.Column("address", sa.Text(), nullable=False, server_default=""))
        batch.add_column(sa.Column("payment_days", sa.Integer(), nullable=True))
    op.create_index("uq_parties_gstin", "parties", ["gstin"], unique=True,
                    postgresql_where=sa.text("gstin <> ''"), sqlite_where=sa.text("gstin <> ''"))


def downgrade() -> None:
    op.drop_index("uq_parties_gstin", table_name="parties")
    with op.batch_alter_table("parties") as batch:
        batch.drop_column("payment_days")
        batch.drop_column("address")
        for name, _ in reversed(TEXT_COLUMNS):
            batch.drop_column(name)
