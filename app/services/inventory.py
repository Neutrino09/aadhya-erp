"""Stock movements. Every change to stock goes through post_movements()."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ACTIVE, Inventory, Part, StockTransaction
from .common import InsufficientStock, Invalid, NotFound, dec, f4, q4

TXN_LABELS = {
    "RECEIPT": "Stock In",
    "ADJUSTMENT": "Adjustment",
    "PROD_ISSUE": "Production issue",
    "PROD_RECEIPT": "Production output",
    "SALE": "Sale",
}


@dataclass
class Movement:
    part_id: int
    qty: Decimal  # positive = into stock, negative = out of stock
    txn_type: str
    rate: Optional[Decimal] = None


def get_part(db: Session, part_id: int) -> Part:
    part = db.get(Part, part_id)
    if part is None:
        raise NotFound("Part not found")
    return part


def ensure_inventory(db: Session, part_id: int) -> Inventory:
    inv = db.get(Inventory, part_id)
    if inv is None:
        inv = Inventory(
            part_id=part_id,
            qty_on_hand=Decimal("0"),
            min_level=Decimal("0"),
            critical_level=Decimal("0"),
            rate=Decimal("0"),
        )
        db.add(inv)
        db.flush()
    return inv


def lock_inventory(db: Session, part_ids: Iterable[int]) -> dict[int, Inventory]:
    """Load (and on PostgreSQL row-lock) the inventory rows, creating missing ones."""
    ids = sorted(set(part_ids))
    db.flush()  # write pending changes first; populate_existing below reloads rows from the database
    rows = (
        db.execute(
            select(Inventory)
            .where(Inventory.part_id.in_(ids))
            .order_by(Inventory.part_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        .scalars()
        .all()
    )
    found = {row.part_id: row for row in rows}
    for pid in ids:
        if pid not in found:
            found[pid] = ensure_inventory(db, pid)
    return found


def describe_shortages(db: Session, shortages: list[tuple[int, Decimal, Decimal]]) -> list[dict]:
    parts = {p.id: p for p in db.execute(select(Part).where(Part.id.in_([s[0] for s in shortages]))).scalars()}
    result = []
    for pid, required, available in shortages:
        part = parts.get(pid)
        result.append(
            {
                "part_id": pid,
                "part_no": part.part_no if part else "",
                "part_name": part.part_name if part else "",
                "unit": part.unit if part else "",
                "required": f4(required),
                "available": f4(available),
                "short_by": f4(required - available),
            }
        )
    return result


def _raise_if_short(db: Session, movements: list[Movement], before: dict[int, Decimal]) -> None:
    net: dict[int, Decimal] = defaultdict(Decimal)
    for m in movements:
        net[m.part_id] += q4(m.qty)
    shortages = [(pid, -delta, before[pid]) for pid, delta in net.items() if delta < 0 and before[pid] + delta < 0]
    if shortages:
        raise InsufficientStock(describe_shortages(db, shortages))


def check_stock(db: Session, movements: list[Movement]) -> None:
    """Lock the stock rows and raise InsufficientStock if the movements can't be posted.

    Call this before creating a sale or production document, so a refused
    posting never uses up a document number (on PostgreSQL an id taken by a
    rolled-back insert is gone for good). The rows stay locked until commit,
    so the post_movements() that follows sees the same stock.
    """
    if movements:
        inv = lock_inventory(db, [m.part_id for m in movements])
        _raise_if_short(db, movements, {pid: dec(row.qty_on_hand) for pid, row in inv.items()})


def post_movements(
    db: Session,
    movements: list[Movement],
    *,
    doc_date: date,
    ref_type: str = "",
    ref_id: Optional[int] = None,
    reference: str = "",
    note: str = "",
    allow_negative: bool = False,
) -> tuple[dict[int, Inventory], dict[int, Decimal]]:
    """Apply stock movements atomically.

    Raises InsufficientStock (and changes nothing) if any part would go below zero.
    Returns the locked inventory rows and each part's balance before posting.
    """
    if not movements:
        return {}, {}
    inv = lock_inventory(db, [m.part_id for m in movements])
    before = {pid: dec(row.qty_on_hand) for pid, row in inv.items()}
    if not allow_negative:
        _raise_if_short(db, movements, before)

    for m in movements:
        row = inv[m.part_id]
        row.qty_on_hand = q4(dec(row.qty_on_hand) + q4(m.qty))
        db.add(
            StockTransaction(
                doc_date=doc_date,
                part_id=m.part_id,
                txn_type=m.txn_type,
                qty=q4(m.qty),
                balance_after=row.qty_on_hand,
                rate=m.rate,
                ref_type=ref_type,
                ref_id=ref_id,
                reference=(reference or "")[:120],
                note=note or "",
            )
        )
    db.flush()
    return inv, before


def receive(
    db: Session,
    *,
    part_id: int,
    qty,
    rate=None,
    doc_date: date,
    reference: str = "",
    note: str = "",
) -> Inventory:
    part = get_part(db, part_id)
    if part.status != ACTIVE:
        raise Invalid(f"{part.part_no} is inactive. Activate it in Part Master before receiving stock.")
    qty = q4(qty)
    if qty <= 0:
        raise Invalid("Quantity must be greater than 0")
    rate_d = None if rate is None else q4(rate)
    if rate_d is not None and rate_d < 0:
        raise Invalid("Rate can't be negative")
    inv, _ = post_movements(
        db,
        [Movement(part_id, qty, "RECEIPT", rate_d)],
        doc_date=doc_date,
        ref_type="RECEIPT",
        reference=reference,
        note=note,
    )
    row = inv[part_id]
    if rate_d is not None:
        row.rate = rate_d  # the latest purchase rate becomes the valuation rate
    return row


def adjust(db: Session, *, part_id: int, counted_qty, reason: str, doc_date: date) -> tuple[Inventory, Decimal]:
    get_part(db, part_id)
    counted = q4(counted_qty)
    if counted < 0:
        raise Invalid("Counted quantity can't be negative")
    reason = (reason or "").strip()
    if not reason:
        raise Invalid("Enter a reason for the adjustment")
    row = lock_inventory(db, [part_id])[part_id]
    delta = counted - dec(row.qty_on_hand)
    if delta != 0:
        post_movements(
            db,
            [Movement(part_id, delta, "ADJUSTMENT")],
            doc_date=doc_date,
            ref_type="ADJUSTMENT",
            reference=reason[:120],
            note=reason,
            allow_negative=True,
        )
    return row, delta


def set_levels(db: Session, *, part_id: int, min_level=None, critical_level=None, rate=None) -> Inventory:
    get_part(db, part_id)
    row = lock_inventory(db, [part_id])[part_id]
    for name, value in (("min_level", min_level), ("critical_level", critical_level), ("rate", rate)):
        if value is None:
            continue
        value = q4(value)
        if value < 0:
            raise Invalid("Levels and rate can't be negative")
        setattr(row, name, value)
    return row
