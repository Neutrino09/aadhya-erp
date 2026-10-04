"""Gap-free document numbers (CLAUDE.md: numbers have no gaps; GST invoices need consecutive numbers).

next_number() locks the counter row, raises it and returns the new value, all inside the caller's
transaction: if the save fails, the rollback gives the number back. Take the number only after the
stock check, so a refused document never even asks for one. On PostgreSQL the row lock makes two
saves at the same moment wait for each other; on SQLite every write transaction already runs alone.
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DocCounter

PRODUCTION = "PRD"
SALE = "SAL"


def next_number(db: Session, name: str) -> int:
    counter = db.execute(
        select(DocCounter).where(DocCounter.name == name).with_for_update()
        # read the locked row afresh: a counter already loaded in this session may be out of date
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if counter is None:  # made by migration 0006; missing means the database wasn't upgraded
        raise RuntimeError(f"No number counter '{name}': run the database upgrade (the app does this on start)")
    counter.last_value += 1
    db.flush()
    return counter.last_value
