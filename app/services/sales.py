"""Sales: a simple one-line sale that takes finished stock out.

Later this grows into quotations, sales orders, invoices and customer history.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from ..models import ACTIVE, Part, Party, Sale
from .common import Invalid, NotFound, q2, q4
from .inventory import Movement, check_stock, post_movements
from . import numbering


def post_sale(
    db: Session,
    *,
    doc_date: date,
    party_id: int,
    part_id: int,
    qty,
    rate,
    reference: str = "",
    note: str = "",
) -> Sale:
    party = db.get(Party, party_id)
    if party is None:
        raise NotFound("Party not found")
    if party.status != ACTIVE:
        raise Invalid(f"Party {party.party_code} is inactive")
    part = db.get(Part, part_id)
    if part is None:
        raise NotFound("Part not found")
    if part.status != ACTIVE:
        raise Invalid(f"Part {part.part_no} is inactive")
    qty, rate = q4(qty), q4(rate)
    if qty <= 0:
        raise Invalid("Quantity must be greater than 0")
    if rate < 0:
        raise Invalid("Rate can't be negative")

    movements = [Movement(part.id, -qty, "SALE", rate)]
    check_stock(db, movements)  # refuse before a sale number is used

    sale = Sale(
        doc_no=numbering.next_number(db, numbering.SALE),
        doc_date=doc_date,
        party_id=party.id,
        part_id=part.id,
        qty=qty,
        rate=rate,
        amount=q2(qty * rate),
        reference=(reference or "").strip()[:120],
        note=note or "",
    )
    db.add(sale)
    db.flush()
    post_movements(
        db,
        movements,
        doc_date=doc_date,
        ref_type="SALE",
        ref_id=sale.id,
        reference=sale.number,
        note=f"{party.party_name}" + (f" · {sale.reference}" if sale.reference else ""),
    )
    return sale
