"""Production: work out component requirements and post a production run.

A production run consumes every active component in the item's Item Master
Data (qty per item x production qty) and adds the produced quantity to the
item's own stock. Nothing is posted if any component is short.

Later this is the place to plug in multi-level BOMs, scrap factors,
routings and work orders.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import ACTIVE, Inventory, Item, ItemLine, ProductionLine, ProductionOrder
from .common import Invalid, NotFound, dec, f4, q4
from .inventory import Movement, check_stock, post_movements
from . import numbering


def get_item(db: Session, item_id: int) -> Item:
    item = db.execute(
        select(Item)
        .where(Item.id == item_id)
        .options(selectinload(Item.part), selectinload(Item.lines).selectinload(ItemLine.part))
    ).scalar_one_or_none()
    if item is None:
        raise NotFound("Item not found")
    return item


def component_totals(item: Item, multiplier=Decimal("1"), into: "OrderedDict[int, dict] | None" = None):
    """Each component's quantity for `multiplier` pieces of the item (active lines only), keyed by part id.

    Pass `into` to add several items together (a set): a part used by both adds up in one row.
    """
    lines = [line for line in item.lines if line.status == ACTIVE]
    if not lines:
        raise Invalid(f"{item.part.part_no} has no active components in its Bill of Material")
    per_part: "OrderedDict[int, dict]" = into if into is not None else OrderedDict()
    for line in lines:
        entry = per_part.setdefault(
            line.part_id,
            {"sr_no": line.sr_no, "part": line.part, "component_name": line.component_name, "qty_per": Decimal("0")},
        )
        entry["qty_per"] += dec(line.qty) * dec(multiplier)
    return per_part


def requirement_rows(db: Session, per_part: "OrderedDict[int, dict]", qty: Decimal) -> list[dict]:
    """Required (qty_per x qty) against stock for every component."""
    stock = {
        inv.part_id: dec(inv.qty_on_hand)
        for inv in db.execute(select(Inventory).where(Inventory.part_id.in_(list(per_part)))).scalars()
    }
    rows = []
    for pid, entry in per_part.items():
        required = q4(entry["qty_per"] * qty)
        available = stock.get(pid, Decimal("0"))
        after = available - required
        rows.append(
            {
                "sr_no": entry["sr_no"],
                "part_id": pid,
                "part_no": entry["part"].part_no,
                "component_name": entry["component_name"],
                "unit": entry["part"].unit,
                "qty_per": f4(entry["qty_per"]),
                "required": f4(required),
                "available": f4(available),
                "balance_after": f4(after),
                "ok": after >= 0,
            }
        )
    return rows


def requirements(db: Session, item_id: int, qty) -> dict:
    item = get_item(db, item_id)
    qty = q4(qty)
    if qty <= 0:
        raise Invalid("Production quantity must be greater than 0")
    rows = requirement_rows(db, component_totals(item), qty)
    short = [r for r in rows if not r["ok"]]
    return {
        "item_id": item.id,
        "item_code": item.part.part_no,
        "item_name": item.part.part_name,
        "unit": item.part.unit,
        "qty": f4(qty),
        "rows": rows,
        "ok": not short,
        "short_count": len(short),
    }


def check_producible(item: Item) -> None:
    if item.status != ACTIVE:
        raise Invalid(f"{item.part.part_no} is inactive in the Bill of Material")
    if item.part.status != ACTIVE:
        raise Invalid(f"Part {item.part.part_no} is inactive in Part Master")


def movements_for(db: Session, item: Item, qty: Decimal) -> tuple[list[dict], list[Movement]]:
    """The requirement rows for qty pieces of the item and the stock movements that post them."""
    rows = requirement_rows(db, component_totals(item), qty)
    movements = [Movement(r["part_id"], -q4(r["required"]), "PROD_ISSUE") for r in rows]
    movements.append(Movement(item.part_id, qty, "PROD_RECEIPT"))
    return rows, movements


def post_production(
    db: Session, *, item_id: int, qty, doc_date: date, note: str = "", recorded_by: str = ""
) -> ProductionOrder:
    item = get_item(db, item_id)
    check_producible(item)
    qty = q4(qty)
    if qty <= 0:
        raise Invalid("Production quantity must be greater than 0")
    rows, movements = movements_for(db, item, qty)
    check_stock(db, movements)  # refuse before a production number is used
    return write_order(db, item, qty, rows, movements, doc_date=doc_date, note=note, recorded_by=recorded_by)


def write_order(
    db: Session, item: Item, qty: Decimal, rows: list[dict], movements: list[Movement], *,
    doc_date: date, note: str = "", set_id: int | None = None, set_count: Decimal | None = None, recorded_by: str = "",
) -> ProductionOrder:
    """Create the production document and post its stock movements (stock was checked by the caller)."""
    order = ProductionOrder(
        doc_no=numbering.next_number(db, numbering.PRODUCTION),
        doc_date=doc_date, item_id=item.id, part_id=item.part_id, qty=qty, note=note or "",
        set_id=set_id, set_count=set_count, recorded_by=(recorded_by or "")[:120],
    )
    db.add(order)
    db.flush()

    _, before = post_movements(
        db,
        movements,
        doc_date=doc_date,
        ref_type="PRODUCTION",
        ref_id=order.id,
        reference=order.number,
        note=note or "",
    )
    for r in rows:
        db.add(
            ProductionLine(
                production_id=order.id,
                part_id=r["part_id"],
                qty_per=q4(r["qty_per"]),
                required_qty=q4(r["required"]),
                available_before=before.get(r["part_id"], Decimal("0")),
            )
        )
    db.flush()
    return order
