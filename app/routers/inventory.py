"""Inventory API: stock on hand, stock in, adjustments, levels and the stock ledger."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import FLOOR, OWNER
from ..permissions import (
    ANYONE, STOCK_COUNT, STOCK_IN, STOCK_SETTINGS, CurrentUser, NotAllowed, current_user, sees_money,
)
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ACTIVE, Inventory, Part, StockTransaction
from ..schemas import AdjustIn, LevelsIn, ReceiptIn
from ..serializers import inventory_row, txn_out
from ..services import inventory as stock
from ..services import masters
from ..services.common import AppError, Invalid, key_of, q4
from ..services.tabular import number, read_table, text, write_xlsx
from ._common import import_result, today, xlsx_response

router = APIRouter(prefix="/api/inventory", tags=["Inventory"])

IMPORT_COLUMNS = {
    "part_no": ["Part No.", "Part No", "Part Number", "Part Code"],
    "counted": ["Counted Qty", "Counted", "On Hand", "Stock", "Closing Stock", "Physical Stock", "Qty"],
    "rate": ["Rate", "Rate/nos", "Valuation Rate", "Price"],
    "min_level": ["Low Level", "Low Stock Level", "Min Level", "Minimum Level", "Reorder Level"],
    "critical_level": ["Critical Level", "Critical Stock Level", "Critical"],
}


def _floor_level_differs(raw, stored) -> bool:
    """A level cell in Floor's count sheet: anything but empty or the stored level (another number, or text)."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return False
    try:
        return q4(number(raw, "Level")) != q4(stored)
    except AppError:
        return True


def _row(db: Session, part_id: int, user: CurrentUser) -> dict:
    part = db.execute(
        select(Part).where(Part.id == part_id).options(selectinload(Part.inventory)).execution_options(
            populate_existing=True
        )
    ).scalar_one()
    return inventory_row(part, part.inventory, money=sees_money(user))


@router.get("", dependencies=[Depends(ANYONE)])
def list_inventory(include_inactive: bool = False, user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    stmt = select(Part, Inventory).outerjoin(Inventory, Inventory.part_id == Part.id)
    if not include_inactive:
        stmt = stmt.where(Part.status == ACTIVE)
    rows = db.execute(stmt.order_by(Part.part_no_key)).all()
    money = sees_money(user)
    return [inventory_row(part, inv, money=money) for part, inv in rows]


@router.get("/transactions", dependencies=[Depends(ANYONE)])
def list_transactions(
    part_id: Optional[int] = None,
    limit: int = Query(100, ge=1, le=1000),
    user: CurrentUser = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(StockTransaction).options(selectinload(StockTransaction.part))
    if part_id is not None:
        stmt = stmt.where(StockTransaction.part_id == part_id)
    txns = db.execute(stmt.order_by(StockTransaction.id.desc()).limit(limit)).scalars()
    money = sees_money(user)
    return [txn_out(t, money=money) for t in txns]


@router.post("/receipt", status_code=201, dependencies=[Depends(STOCK_IN)])
def stock_in(
    body: ReceiptIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    if body.rate is not None and not sees_money(user):
        raise NotAllowed("Leave the rate empty: the owner or accounts enter rates.")
    doc_date = body.doc_date or today()
    row = stock.receive(
        db,
        part_id=body.part_id,
        qty=body.qty,
        rate=body.rate,
        doc_date=doc_date,
        reference=body.reference,
        note=body.note,
    )
    part = stock.get_part(db, body.part_id)
    rate_text = f", rate {trail.rate(body.rate)}" if body.rate is not None else ""
    ref_text = f", invoice/GRN {body.reference}" if body.reference else ""
    audit.log(db, "stock.in", f"Stock In: +{trail.qty(q4(body.qty))} {part.unit} {part.part_no} · {part.part_name}"
              f"{ref_text}{rate_text}. Now {trail.qty(row.qty_on_hand)} on hand", entity_id=part.id,
              details={"part_no": part.part_no, "qty": q4(body.qty),
                       "rate": None if body.rate is None else q4(body.rate), "reference": body.reference,
                       "doc_date": doc_date, "balance_after": row.qty_on_hand, "note": body.note})
    db.commit()
    return _row(db, body.part_id, user)


@router.post("/adjust", dependencies=[Depends(STOCK_COUNT)])
def adjust_stock(
    body: AdjustIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    row, delta = stock.adjust(
        db, part_id=body.part_id, counted_qty=body.counted_qty, reason=body.reason, doc_date=body.doc_date or today()
    )
    part = stock.get_part(db, body.part_id)
    audit.log(db, "stock.count", f"Count correction {part.part_no} · {part.part_name}: counted "
              f"{trail.qty(row.qty_on_hand)} {part.unit} ({'+' if delta > 0 else ''}{trail.qty(delta)}). Reason: {body.reason}",
              entity_id=part.id, details={"part_no": part.part_no, "counted": row.qty_on_hand, "change": delta,
                                          "reason": body.reason})
    db.commit()
    return {**_row(db, body.part_id, user), "adjusted_by": float(delta)}


@router.put("/{part_id}/settings", dependencies=[Depends(STOCK_SETTINGS)])
def set_levels(
    part_id: int, body: LevelsIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    min_level, critical_level = body.min_level, body.critical_level
    if user.role != OWNER:  # Accounts: the rate only. Levels sent back unchanged with the form are fine,
        current = db.get(Inventory, part_id)  # but are never written (so a level the owner just saved stays)
        for name in ("min_level", "critical_level"):
            given = getattr(body, name)
            if given is not None and q4(given) != q4(getattr(current, name, 0) if current else 0):
                raise NotAllowed("Only the owner can change the low and critical levels.")
        min_level = critical_level = None
    part = stock.get_part(db, part_id)
    existing = db.get(Inventory, part_id)
    fields = ("min_level", "critical_level", "rate")
    before = trail.snapshot(existing, fields) if existing else {f: "0" for f in fields}
    row = stock.set_levels(db, part_id=part_id, min_level=min_level, critical_level=critical_level, rate=body.rate)
    diff = trail.changed(before, row)
    audit.log(db, "stock.settings", f"{part.part_no} · {part.part_name}: "
              f"{trail.changed_text(diff, {'min_level': 'Low level', 'critical_level': 'Critical level', 'rate': 'Rate'})}",
              entity_id=part.id, details={"part_no": part.part_no, "changed": diff})
    db.commit()
    return _row(db, part_id, user)


@router.get("/export", dependencies=[Depends(ANYONE)])
def export_inventory(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Part, Inventory).outerjoin(Inventory, Inventory.part_id == Part.id).order_by(Part.part_no_key)
    ).all()
    money = sees_money(user)  # Floor and Viewer: quantities only, built without rate and value
    headers = [
        ("Part No.", 18, "text"),
        ("Part Name", 36, "text"),
        ("Category", 18, "text"),
        ("Unit", 8, "text"),
        ("On Hand", 12, "qty"),
        ("Low Level", 12, "qty"),
        ("Critical Level", 13, "qty"),
        *([("Rate", 12, "money"), ("Value", 14, "money")] if money else []),
        ("Stock Status", 14, "text"),
        ("Part Status", 12, "text"),
    ]
    data = []
    total = 0.0
    for part, inv in rows:
        r = inventory_row(part, inv, money=money)
        line = [r["part_no"], r["part_name"], r["category"], r["unit"], r["qty_on_hand"], r["min_level"],
                r["critical_level"]]
        if money:
            total += r["value"]
            line += [r["rate"], r["value"]]
        data.append(line + [r["stock_status_label"], r["part_status"]])
    total_row = ["", "Total stock value", "", "", "", "", "", "", round(total, 2), "", ""] if money else None
    return xlsx_response(write_xlsx("Inventory", headers, data, total_row=total_row), "inventory.xlsx")


@router.post("/import", dependencies=[Depends(STOCK_COUNT)])
async def import_stock_count(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    reason: str = Query("Stock count import", max_length=120),
    user: CurrentUser = Depends(current_user),
    audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    """Set on-hand quantities from a count sheet (and optionally rates and levels)."""
    content = await file.read()
    rows = read_table(file.filename or "", content, IMPORT_COLUMNS, "part_no")
    adjusted = unchanged = settings_updated = 0
    levels_ignored = 0  # Floor: rows whose level columns were left as they are
    lowered_parts: list[str] = []  # owner: parts whose low or critical level the file lowers (often an old file)
    counted_changes: list[dict] = []
    settings_changes: list[dict] = []
    errors: list[dict] = []
    seen: dict[str, int] = {}
    doc_date = today()
    for row_no, rec in rows:
        try:
            part_no = text(rec.get("part_no"))
            if not part_no:
                continue
            key = key_of(part_no)
            if key in seen:
                raise Invalid(f"{part_no} appears twice in the file (also row {seen[key]})")
            seen[key] = row_no
            part = masters.find_part_by_no(db, part_no)
            if part is None:
                raise Invalid(f"{part_no} isn't in Part Master")
            counted = number(rec.get("counted"), "Counted Qty")
            rate = number(rec.get("rate"), "Rate")
            current = db.get(Inventory, part.id)
            stored = {"min_level": current.min_level if current else 0,
                      "critical_level": current.critical_level if current else 0}
            ignored = lowered = False
            if user.role == FLOOR:
                # Floor imports counted quantities only. Level columns aren't even read as numbers: whatever
                # they hold is left as it is and counted in the answer, so a count sheet exported before the
                # owner changed levels (e.g. Suggested levels) still imports (reviewer, 6 Oct 2026).
                # Any rate is refused.
                if rate is not None:
                    raise Invalid(f"{part_no}: leave Rate empty. Floor imports counted quantities only")
                ignored = any(_floor_level_differs(rec.get(f), stored[f]) for f in stored)
                min_level = critical_level = None
            else:
                min_level = number(rec.get("min_level"), "Low Level")
                critical_level = number(rec.get("critical_level"), "Critical Level")
                lowered = any(value is not None and q4(value) < q4(stored[f])
                              for f, value in (("min_level", min_level), ("critical_level", critical_level)))
            for label, value in (("Counted Qty", counted), ("Rate", rate), ("Low Level", min_level),
                                 ("Critical Level", critical_level)):
                if value is not None and value < 0:
                    raise Invalid(f"{label} for {part_no} can't be negative")
            if any(v is not None for v in (rate, min_level, critical_level)):
                current = db.get(Inventory, part.id)
                levels = ("min_level", "critical_level", "rate")
                before = trail.snapshot(current, levels) if current else {f: "0" for f in levels}
                row = stock.set_levels(db, part_id=part.id, min_level=min_level, critical_level=critical_level, rate=rate)
                if db.is_modified(row):  # count real changes only
                    settings_updated += 1
                    settings_changes.append({"part_no": part.part_no, "changed": trail.changed(before, row)})
            if counted is not None:
                _, delta = stock.adjust(db, part_id=part.id, counted_qty=q4(counted), reason=reason, doc_date=doc_date)
                if delta != 0:
                    counted_changes.append({"part_no": part.part_no, "counted": q4(counted), "change": delta})
                    adjusted += 1
                else:
                    unchanged += 1
            # counted only for rows that passed every check above
            if ignored:
                levels_ignored += 1
            if lowered:
                lowered_parts.append(part.part_no)
        except AppError as exc:
            errors.append({"row": row_no, "message": exc.message})
    if dry_run or errors:
        db.rollback()
    else:
        audit.log(db, "stock.import", f"Imported stock count '{file.filename}': {adjusted} adjusted, {unchanged} unchanged, "
                  f"{settings_updated} settings updated. Reason: {reason}",
                  details={"file": file.filename, "reason": reason, "rows": len(rows), "adjusted": adjusted,
                           "unchanged": unchanged, "settings_updated": settings_updated, "changes": counted_changes,
                           "settings_changes": settings_changes, "levels_left_as_they_are": levels_ignored,
                           "levels_lowered": lowered_parts})
        db.commit()
    return import_result(
        dry_run=dry_run, total=len(rows), errors=errors, adjusted=adjusted, unchanged=unchanged,
        settings_updated=settings_updated, levels_ignored=levels_ignored, levels_lowered=len(lowered_parts),
        levels_lowered_parts=lowered_parts[:20],
    )
