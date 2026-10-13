"""Sets: items that are built together, e.g. one bus = 1 LH + 1 RH hatrack.

"Record a set" posts production of every item in the set in one go: all of it or
nothing. Each item still gets its own production number (PRD-...), so stock
history, Bill of Material and sales keep working per item.
"""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from decimal import Decimal

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, selectinload

from ..models import ACTIVE, Item, ItemLine, ItemSet, ItemSetLine, ProductionOrder
from .common import Conflict, Invalid, NotFound, f4, key_of, q4
from .inventory import check_stock
from .production import check_producible, component_totals, movements_for, requirement_rows, write_order


def load(db: Session, set_id: int) -> ItemSet:
    item_set = db.execute(
        select(ItemSet)
        .where(ItemSet.id == set_id)
        .options(
            selectinload(ItemSet.lines).selectinload(ItemSetLine.item).selectinload(Item.part),
            selectinload(ItemSet.lines).selectinload(ItemSetLine.item).selectinload(Item.lines).selectinload(ItemLine.part),
        )
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if item_set is None:
        raise NotFound("Set not found")
    return item_set


def list_all(db: Session) -> list[ItemSet]:
    return list(
        db.execute(
            select(ItemSet).options(selectinload(ItemSet.lines).selectinload(ItemSetLine.item).selectinload(Item.part))
        ).scalars()
    )


def used_set_ids(db: Session) -> set[int]:
    return {row[0] for row in db.execute(select(ProductionOrder.set_id).where(ProductionOrder.set_id.is_not(None)).distinct())}


def is_used(db: Session, set_id: int) -> bool:
    return bool(db.execute(select(exists().where(ProductionOrder.set_id == set_id))).scalar())


def sets_with_item(db: Session, item_id: int) -> list[str]:
    rows = db.execute(
        select(ItemSet.code).join(ItemSetLine, ItemSetLine.set_id == ItemSet.id).where(ItemSetLine.item_id == item_id)
    )
    return [row[0] for row in rows]


def _check_code_free(db: Session, code: str, exclude_id: int | None = None) -> None:
    stmt = select(ItemSet).where(ItemSet.code_key == key_of(code))
    if exclude_id is not None:
        stmt = stmt.where(ItemSet.id != exclude_id)
    other = db.execute(stmt).scalars().first()
    if other is not None:
        raise Conflict(f"Set code {code} is already used by '{other.name}'")


def _clean_lines(db: Session, lines: list[dict], current_item_ids: set[int]) -> list[tuple[Item, Decimal]]:
    if not lines:
        raise Invalid("A set needs at least one item")
    seen: set[int] = set()
    result = []
    for line in lines:
        item = db.execute(select(Item).where(Item.id == line["item_id"]).options(selectinload(Item.part))).scalar_one_or_none()
        if item is None:
            raise NotFound("Item not found")
        if item.id in seen:
            raise Invalid(f"{item.part.part_no} is in the set twice. Put it in once, with the quantity per set.")
        seen.add(item.id)
        if item.status != ACTIVE and item.id not in current_item_ids:
            raise Invalid(f"{item.part.part_no} is inactive in the Bill of Material")
        qty = q4(line["qty"])
        if qty <= 0:
            raise Invalid(f"Quantity of {item.part.part_no} per set must be greater than 0")
        result.append((item, qty))
    return result


def _plan(value) -> Decimal:
    plan = q4(value)
    if plan < 0:
        raise Invalid("Sets a month can't be negative")
    return plan


def create(db: Session, *, code: str, name: str, notes: str, lines: list[dict], monthly_plan=None) -> ItemSet:
    _check_code_free(db, code)
    cleaned = _clean_lines(db, lines, set())
    item_set = ItemSet(code=code, code_key=key_of(code), name=name, notes=notes or "", status=ACTIVE,
                       monthly_plan=_plan(monthly_plan or 0))
    db.add(item_set)
    db.flush()
    for item, qty in cleaned:
        db.add(ItemSetLine(set_id=item_set.id, item_id=item.id, qty=qty))
    db.flush()
    return item_set


def update(
    db: Session, item_set: ItemSet, *, code: str, name: str, notes: str, lines: list[dict], monthly_plan=None
) -> ItemSet:
    """`monthly_plan` None = unchanged."""
    _check_code_free(db, code, exclude_id=item_set.id)
    cleaned = _clean_lines(db, lines, {line.item_id for line in item_set.lines})
    item_set.code, item_set.code_key, item_set.name, item_set.notes = code, key_of(code), name, notes or ""
    if monthly_plan is not None:
        item_set.monthly_plan = _plan(monthly_plan)
    # Past production keeps its own quantities, so the contents can change at any time.
    existing = {line.item_id: line for line in item_set.lines}
    keep = {item.id for item, _ in cleaned}
    for item_id, line in existing.items():
        if item_id not in keep:
            item_set.lines.remove(line)
    db.flush()
    for item, qty in cleaned:
        if item.id in existing:
            existing[item.id].qty = qty
        else:
            db.add(ItemSetLine(set_id=item_set.id, item_id=item.id, qty=qty))
    db.flush()
    return item_set


def delete(db: Session, item_set: ItemSet) -> None:
    if is_used(db, item_set.id):
        raise Conflict(f"Set {item_set.code} has been recorded, so it can't be deleted. Set it to Inactive instead.")
    db.delete(item_set)
    db.flush()


def _count(value) -> Decimal:
    count = q4(value)
    if count <= 0:
        raise Invalid("Number of sets must be greater than 0")
    return count


def _items(item_set: ItemSet, count: Decimal) -> list[tuple[Item, Decimal]]:
    """Each item in the set with the quantity `count` sets take."""
    if not item_set.lines:
        raise Invalid(f"Set {item_set.code} has no items")
    return [(line.item, q4(line.qty * count)) for line in item_set.lines]


def requirements(db: Session, set_id: int, count) -> dict:
    item_set = load(db, set_id)
    count = _count(count)
    per_part: "OrderedDict[int, dict]" = OrderedDict()
    for line in item_set.lines:
        component_totals(line.item, line.qty, into=per_part)  # per set: parts of every item added up
    rows = requirement_rows(db, per_part, count)
    for row in rows:
        row["qty_per_set"] = row.pop("qty_per")
    short = [r for r in rows if not r["ok"]]
    return {
        "set_id": item_set.id,
        "set_code": item_set.code,
        "set_name": item_set.name,
        "count": f4(count),
        "items": [
            {"item_id": item.id, "item_code": item.part.part_no, "item_name": item.part.part_name,
             "unit": item.part.unit, "qty": f4(qty)}
            for item, qty in _items(item_set, count)
        ],
        "rows": rows,
        "ok": not short,
        "short_count": len(short),
    }


def record(
    db: Session, *, set_id: int, count, doc_date: date, note: str = "", recorded_by: str = ""
) -> tuple[ItemSet, list[ProductionOrder]]:
    """Post production of every item in `count` sets. Checks the stock of all of them first: all or nothing."""
    item_set = load(db, set_id)
    if item_set.status != ACTIVE:
        raise Invalid(f"Set {item_set.code} is inactive")
    count = _count(count)
    plans = []
    all_movements = []
    for item, qty in _items(item_set, count):
        check_producible(item)
        rows, movements = movements_for(db, item, qty)
        plans.append((item, qty, rows, movements))
        all_movements.extend(movements)
    check_stock(db, all_movements)  # the whole set at once, before any production number is used
    note = note or ""
    orders = [
        write_order(db, item, qty, rows, movements, doc_date=doc_date, note=note, set_id=item_set.id, set_count=count,
                    recorded_by=recorded_by)
        for item, qty, rows, movements in plans
    ]
    return item_set, orders
