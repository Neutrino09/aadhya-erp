"""Bill of Material API (once Item Master Data): producible items and their component lines."""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..permissions import MASTER_READ, MASTER_WRITE, CurrentUser, current_user, sees_money
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ACTIVE, INACTIVE, Item, ItemLine, ProductionOrder
from ..schemas import ItemCreate, ItemLineIn, ItemUpdate, StatusIn
from ..serializers import item_out, line_cost, line_out
from ..services import masters, sets
from ..services.common import AppError, Conflict, Invalid, NotFound, dec, key_of, normalize_unit, q4
from ..services.fields import clean_extra, list_fields
from ..services.tabular import norm, number, read_table, text, write_xlsx
from ._common import check_code, import_result, xlsx_response

router = APIRouter(prefix="/api/items", tags=["Bill of Material"])

IMPORT_COLUMNS = {
    "part_no": ["Part No.", "Part No", "Part Number", "Part Code"],
    "sr_no": ["Sr. No.", "Sr No", "S.No", "S No", "Sr", "Serial No"],
    "component_name": ["Component Name", "Component", "Item Description", "Description", "Part Name"],
    "material": ["Material"],
    "qty": ["Qty", "Quantity", "Qty/Assy", "Qty per"],
    "unit": ["Unit", "UOM"],
    "rate": ["Rate/nos", "Rate", "Price", "Unit Price", "Rate per nos"],
    "remark": ["Remark", "Remarks"],
    "status": ["Status"],
    "category": ["Category"],
}
# Rows without a Part No. whose name starts like this are totals (e.g. "Sum (active lines)"), not components.
SKIP_PREFIXES = ("sum", "total", "grandtotal", "subtotal")


LINE_FIELDS = ("sr_no", "part_id", "component_name", "material", "qty", "rate", "remark", "status", "extra")
LINE_LABELS = {"sr_no": "Sr. No.", "part_id": "Part", "component_name": "Component Name", "material": "Material",
               "qty": "Qty", "rate": "Rate/nos", "remark": "Remark", "status": "Status", "extra": "Extra columns"}


def _load(db: Session, item_id: int) -> Item:
    item = db.execute(
        select(Item)
        .where(Item.id == item_id)
        .options(selectinload(Item.part), selectinload(Item.lines).selectinload(ItemLine.part))
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if item is None:
        raise NotFound("Item not found")
    return item


def _produced(db: Session, item_id: int) -> bool:
    return bool(db.execute(select(func.count(ProductionOrder.id)).where(ProductionOrder.item_id == item_id)).scalar())


def _next_sr(item: Item) -> int:
    return max((line.sr_no for line in item.lines), default=0) + 1


def _line_part(db: Session, item: Item, part_id: int, current_part_id: int | None = None):
    part = masters.get_part(db, part_id)
    if part.id == item.part_id:
        raise Invalid("An item can't contain itself")
    if part.status != ACTIVE and part.id != current_part_id:
        raise Invalid(f"{part.part_no} is inactive in Part Master")
    return part


@router.get("", dependencies=[Depends(MASTER_READ)])
def list_items(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    produced = {row[0] for row in db.execute(select(ProductionOrder.item_id).distinct())}
    items = db.execute(
        select(Item).options(selectinload(Item.part), selectinload(Item.lines).selectinload(ItemLine.part))
    ).scalars()
    money = sees_money(user)  # Floor reads these lists to produce: without rates, costs and custom columns
    result = [item_out(i, produced=i.id in produced, money=money) for i in items]
    return sorted(result, key=lambda i: key_of(i["item_code"]))


@router.post("", status_code=201, dependencies=[Depends(MASTER_WRITE)])
def create_item(body: ItemCreate, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    part = masters.get_part(db, body.part_id)
    if part.status != ACTIVE:
        raise Invalid(f"{part.part_no} is inactive in Part Master")
    if db.execute(select(Item.id).where(Item.part_id == part.id)).scalar_one_or_none():
        raise Conflict(f"{part.part_no} already has a Bill of Material")
    item = Item(part_id=part.id, notes=body.notes)
    db.add(item)
    db.flush()
    audit.log(db, "item.create", f"Created Bill of Material for {part.part_no} · {part.part_name}", entity_id=item.id,
              details={"part_no": part.part_no})
    db.commit()
    return item_out(_load(db, item.id), with_lines=True, money=True)  # Owner and Accounts only (MASTER_WRITE)


@router.get("/{item_id}", dependencies=[Depends(MASTER_READ)])
def get_item(item_id: int, user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    return item_out(_load(db, item_id), with_lines=True, produced=_produced(db, item_id), money=sees_money(user))


@router.put("/{item_id}", dependencies=[Depends(MASTER_WRITE)])
def update_item(item_id: int, body: ItemUpdate, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item = _load(db, item_id)
    before = trail.snapshot(item, ("notes", "status"))
    if body.notes is not None:
        item.notes = body.notes
    if body.status is not None:
        item.status = body.status
    diff = trail.changed(before, item)
    audit.log(db, "item.update", f"Edited item {item.part.part_no}: {trail.changed_text(diff, {'notes': 'Notes', 'status': 'Status'})}",
              entity_id=item.id, details={"changed": diff})
    db.commit()
    return item_out(_load(db, item_id), with_lines=True, produced=_produced(db, item_id), money=True)  # MASTER_WRITE


@router.delete("/{item_id}", status_code=204, dependencies=[Depends(MASTER_WRITE)])
def delete_item(item_id: int, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item = _load(db, item_id)
    if _produced(db, item_id):
        raise Conflict(f"{item.part.part_no} has production posted, so it can't be deleted. Set it to Inactive instead.")
    in_sets = sets.sets_with_item(db, item.id)
    if in_sets:
        raise Conflict(f"{item.part.part_no} is in set {', '.join(in_sets)}. Remove it from the set first (Production Planning, Sets).")
    part_no = item.part.part_no
    db.delete(item)
    audit.log(db, "item.delete", f"Deleted Bill of Material for {part_no}", entity_id=item_id, details={"part_no": part_no})
    db.commit()


@router.post("/{item_id}/lines", status_code=201, dependencies=[Depends(MASTER_WRITE)])
def add_line(item_id: int, body: ItemLineIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item = _load(db, item_id)
    part = _line_part(db, item, body.part_id)
    line = ItemLine(
        item_id=item.id,
        sr_no=body.sr_no or _next_sr(item),
        part_id=part.id,
        component_name=body.component_name or part.part_name,
        material=body.material,
        qty=q4(body.qty),
        rate=q4(body.rate),
        remark=body.remark,
        extra=clean_extra(db, "item_line", body.extra),
    )
    db.add(line)
    db.flush()
    audit.log(db, "item.line_add", f"{item.part.part_no}: added component {part.part_no} · {line.component_name}, "
              f"qty {trail.qty(line.qty)}, rate {trail.rate(line.rate)}", entity_id=item.id,
              details={"line_id": line.id, "part_no": part.part_no, **trail.snapshot(line, LINE_FIELDS)})
    db.commit()
    return line_out(db.execute(select(ItemLine).where(ItemLine.id == line.id).options(selectinload(ItemLine.part))).scalar_one(), money=True)  # MASTER_WRITE: Owner and Accounts


def _get_line(db: Session, item_id: int, line_id: int) -> ItemLine:
    line = db.execute(
        select(ItemLine).where(ItemLine.id == line_id, ItemLine.item_id == item_id).options(selectinload(ItemLine.part))
    ).scalar_one_or_none()
    if line is None:
        raise NotFound("Line not found")
    return line


@router.put("/{item_id}/lines/{line_id}", dependencies=[Depends(MASTER_WRITE)])
def update_line(
    item_id: int, line_id: int, body: ItemLineIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)
):
    item = _load(db, item_id)
    line = _get_line(db, item_id, line_id)
    before = trail.snapshot(line, LINE_FIELDS)
    part = _line_part(db, item, body.part_id, current_part_id=line.part_id)
    line.part_id = part.id
    line.sr_no = body.sr_no or line.sr_no
    line.component_name = body.component_name or part.part_name
    line.material = body.material
    line.qty = q4(body.qty)
    line.rate = q4(body.rate)
    line.remark = body.remark
    line.extra = clean_extra(db, "item_line", body.extra, line.extra)
    diff = trail.changed(before, line)
    audit.log(db, "item.line_edit", f"{item.part.part_no}: edited component {part.part_no}: "
              f"{trail.changed_text(diff, LINE_LABELS)}", entity_id=item.id,
              details={"line_id": line.id, "part_no": part.part_no, "changed": diff})
    db.commit()
    return line_out(_get_line(db, item_id, line_id), money=True)  # MASTER_WRITE: Owner and Accounts


@router.post("/{item_id}/lines/{line_id}/status", dependencies=[Depends(MASTER_WRITE)])
def set_line_status(
    item_id: int, line_id: int, body: StatusIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)
):
    line = _get_line(db, item_id, line_id)
    old = line.status
    line.status = body.status
    audit.log(db, "item.line_status", f"{line.item.part.part_no}: component {line.part.part_no} {old} -> {body.status}",
              entity_id=item_id, details={"line_id": line.id, "part_no": line.part.part_no, "status": [old, body.status]})
    db.commit()
    return line_out(_get_line(db, item_id, line_id), money=True)  # MASTER_WRITE: Owner and Accounts


@router.delete("/{item_id}/lines/{line_id}", status_code=204, dependencies=[Depends(MASTER_WRITE)])
def delete_line(item_id: int, line_id: int, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    line = _get_line(db, item_id, line_id)
    details = {"line_id": line.id, "part_no": line.part.part_no, **trail.snapshot(line, LINE_FIELDS)}
    item_no = line.item.part.part_no
    db.delete(line)
    audit.log(db, "item.line_delete", f"{item_no}: removed component {details['part_no']}", entity_id=item_id,
              details=details)
    db.commit()


@router.get("/{item_id}/export", dependencies=[Depends(MASTER_WRITE)])
def export_lines(item_id: int, db: Session = Depends(get_db)):
    item = _load(db, item_id)
    fields = list_fields(db, "item_line", active_only=True)
    headers = [
        ("Sr. No.", 8, "text"),
        ("Part No.", 18, "text"),
        ("Component Name", 36, "text"),
        ("Material", 16, "text"),
        ("Qty", 10, "qty"),
        ("Unit", 8, "text"),
        ("Rate/nos", 12, "money"),
        ("Cost", 14, "money"),
        ("Remark", 36, "text"),
        ("Status", 10, "text"),
    ] + [(f.label, 18, f.field_type) for f in fields]
    rows = []
    total = Decimal("0")
    for line in item.lines:
        cost = line_cost(line)
        if line.status == ACTIVE:
            total += cost
        rows.append(
            [line.sr_no, line.part.part_no, line.component_name, line.material, float(line.qty), line.part.unit,
             float(line.rate), float(round(cost, 2)), line.remark, line.status]
            + [(line.extra or {}).get(f.field_key) for f in fields]
        )
    total_row = ["", "", "Sum (active lines)", "", "", "", "", float(round(total, 2)), "Rs per item", ""] + [""] * len(fields)
    content = write_xlsx(item.part.part_no, headers, rows, total_row=total_row)
    return xlsx_response(content, f"{item.part.part_no}_item_master.xlsx")


@router.post("/{item_id}/import", dependencies=[Depends(MASTER_WRITE)])
async def import_lines(
    item_id: int,
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    create_missing_parts: bool = Query(False),
    audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    item = _load(db, item_id)
    content = await file.read()
    fields = list_fields(db, "item_line", active_only=True)
    columns = dict(IMPORT_COLUMNS)
    for f in fields:
        columns[f"x:{f.field_key}"] = [f.label]
    rows = read_table(file.filename or "", content, columns, "part_no")

    created = updated = unchanged = parts_created = skipped = 0
    new_lines: list[str] = []
    changed_lines: list[dict] = []
    errors: list[dict] = []
    seen: dict[str, int] = {}
    lines_by_part: dict[int, list[ItemLine]] = {}
    for line in item.lines:
        lines_by_part.setdefault(line.part_id, []).append(line)
    next_sr = _next_sr(item)

    for row_no, rec in rows:
        try:
            raw_no = text(rec.get("part_no"))
            name = text(rec.get("component_name"))
            if not raw_no:
                if not name or norm(name).startswith(SKIP_PREFIXES):
                    skipped += 1
                    continue
                raise Invalid(f"Part No. is missing for '{name}'")
            part_no = check_code(raw_no, "Part No.")
            key = key_of(part_no)
            if key in seen:
                raise Invalid(f"Part No. {part_no} appears twice in the file (also row {seen[key]})")
            seen[key] = row_no

            qty = number(rec.get("qty"), "Qty")
            if qty is None or qty <= 0:
                raise Invalid(f"Qty for {part_no} must be greater than 0")
            rate = number(rec.get("rate"), "Rate/nos")
            if rate is not None and rate < 0:
                raise Invalid(f"Rate/nos for {part_no} can't be negative")
            unit = normalize_unit(text(rec.get("unit")))
            sr_value = number(rec.get("sr_no"), "Sr. No.")
            sr_no = int(sr_value) if sr_value and sr_value >= 1 else None
            status = text(rec.get("status")).capitalize() or None
            if status and status not in (ACTIVE, INACTIVE):
                raise Invalid("Status must be Active or Inactive")
            extra = {k[2:]: v for k, v in rec.items() if k.startswith("x:") and v not in (None, "")}

            part = masters.find_part_by_no(db, part_no)
            if part is None:
                if not create_missing_parts:
                    raise Invalid(f"{part_no} isn't in Part Master (tick 'Create missing parts' to add it)")
                if not unit:
                    raise Invalid(f"Unit is needed to create part {part_no}")
                part = masters.create_part(
                    db,
                    part_no=part_no,
                    part_name=name or part_no,
                    unit=unit,
                    category=text(rec.get("category")) or "Uncategorised",
                    description="Created by Bill of Material import",
                )
                parts_created += 1
            elif unit and unit.lower() != normalize_unit(part.unit).lower():
                raise Invalid(f"Unit '{unit}' doesn't match Part Master unit '{part.unit}' for {part_no}")
            if part.id == item.part_id:
                raise Invalid("An item can't contain itself")

            existing = lines_by_part.get(part.id, [])
            if len(existing) > 1:
                raise Invalid(f"{part_no} is on more than one line of this item; edit those lines by hand")
            if existing:
                line = existing[0]
                before = trail.snapshot(line, LINE_FIELDS)
                if sr_no:
                    line.sr_no = sr_no
                if name:
                    line.component_name = name
                if rec.get("material") not in (None, ""):
                    line.material = text(rec.get("material"))
                line.qty = q4(qty)
                if rate is not None:
                    line.rate = q4(rate)
                if rec.get("remark") not in (None, ""):
                    line.remark = text(rec.get("remark"))
                if status:
                    line.status = status
                if extra:
                    line.extra = clean_extra(db, "item_line", extra, line.extra)
                if db.is_modified(line):
                    updated += 1
                    changed_lines.append({"part_no": part_no, "changed": trail.changed(before, line)})
                else:
                    unchanged += 1
            else:
                if part.status != ACTIVE:
                    raise Invalid(f"{part_no} is inactive in Part Master")
                line = ItemLine(
                    item_id=item.id,
                    sr_no=sr_no or next_sr,
                    part_id=part.id,
                    component_name=name or part.part_name,
                    material=text(rec.get("material")),
                    qty=q4(qty),
                    rate=q4(rate or 0),
                    remark=text(rec.get("remark")),
                    status=status or ACTIVE,
                    extra=clean_extra(db, "item_line", extra),
                )
                db.add(line)
                lines_by_part[part.id] = [line]
                next_sr = max(next_sr, line.sr_no) + 1
                created += 1
                new_lines.append(part_no)
            db.flush()
        except AppError as exc:
            errors.append({"row": row_no, "message": exc.message})

    if dry_run or errors:
        db.rollback()
    else:
        audit.log(db, "item.import", f"{item.part.part_no}: imported component list '{file.filename}': {created} new, "
                  f"{updated} updated, {unchanged} unchanged, {parts_created} new parts", entity_id=item.id,
                  details={"file": file.filename, "rows": len(rows), "created": created, "updated": updated,
                           "unchanged": unchanged, "parts_created": parts_created, "skipped": skipped,
                           "new_lines": new_lines, "changed_lines": changed_lines})
        db.commit()
    return import_result(
        dry_run=dry_run,
        total=len(rows),
        errors=errors,
        created=created,
        updated=updated,
        unchanged=unchanged,
        parts_created=parts_created,
        skipped=skipped,
    )
