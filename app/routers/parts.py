"""Part Master API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..permissions import ANYONE, MASTER_WRITE, CurrentUser, current_user, sees_money
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ACTIVE, INACTIVE, Inventory, Item, ItemLine, Part, StockTransaction
from ..schemas import PartIn, StatusIn
from ..serializers import inventory_row, part_out, txn_out
from ..services import masters
from ..services.common import AppError, Invalid, key_of, normalize_unit
from ..services.reorder import clean_lead_days, clean_source
from ..services.fields import list_fields
from ..services.tabular import read_table, text, write_xlsx
from ._common import check_code, import_result, xlsx_response

router = APIRouter(prefix="/api/parts", tags=["Part Master"])

IMPORT_COLUMNS = {
    "part_no": ["Part No.", "Part No", "Part Number", "Part Code", "Code"],
    "part_name": ["Part Name", "Name", "Item Description", "Component Name"],
    "description": ["Description", "Desc"],
    "category": ["Category"],
    "unit": ["Unit", "UOM", "Unit of Measure"],
    "status": ["Status"],
    "source": ["Source"],  # "Vendor" is left for a real vendor list later (option C)
    "lead_days": ["Delivery days", "Delivery time (days)", "Lead days", "Lead time", "Lead time (days)"],
}
LABELS = {"part_name": "Part Name", "unit": "Unit", "category": "Category"}
PART_FIELDS = ("part_no", "part_name", "description", "category", "unit", "status", "extra", "source", "lead_days")
LABELS_ALL = {**LABELS, "part_no": "Part No.", "description": "Description", "status": "Status", "extra": "Extra columns",
              "source": "Source", "lead_days": "Delivery days"}
OPTIONAL = ("source", "lead_days")  # left out of a request = unchanged (older screens and files don't send them)


@router.get("", dependencies=[Depends(ANYONE)])
def list_parts(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    used = masters.used_part_ids(db)
    rows = db.execute(
        select(Part, Inventory).outerjoin(Inventory, Inventory.part_id == Part.id).order_by(Part.part_no_key)
    ).all()
    money = sees_money(user)
    return [part_out(part, inv, part.id in used, money=money) for part, inv in rows]


@router.post("", status_code=201, dependencies=[Depends(MASTER_WRITE)])
def create_part(body: PartIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    part = masters.create_part(
        db,
        part_no=body.part_no,
        part_name=body.part_name,
        description=body.description,
        category=body.category,
        unit=normalize_unit(body.unit),
        status=body.status,
        extra=body.extra,
        source=body.source,
        lead_days=body.lead_days,
    )
    audit.log(db, "part.create", f"Created part {part.part_no} · {part.part_name} ({part.category}, {part.unit})",
              entity_id=part.id, details=trail.snapshot(part, PART_FIELDS))
    db.commit()
    return part_out(part, part.inventory, False, money=True)  # Owner and Accounts only (MASTER_WRITE)


@router.get("/export", dependencies=[Depends(ANYONE)])
def export_parts(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    # custom columns may hold prices: not for Floor and Viewer (see permissions.HIDDEN_KEYS)
    fields = list_fields(db, "part", active_only=True) if sees_money(user) else []
    headers = [
        ("Part No.", 18, "text"),
        ("Part Name", 36, "text"),
        ("Description", 40, "text"),
        ("Category", 18, "text"),
        ("Unit", 8, "text"),
        ("Status", 10, "text"),
        ("Source", 16, "text"),
        ("Delivery days", 14, "text"),
    ] + [(f.label, 18, f.field_type) for f in fields]
    parts = db.execute(select(Part).order_by(Part.part_no_key)).scalars()
    rows = [
        [p.part_no, p.part_name, p.description, p.category, p.unit, p.status, p.source or None, p.lead_days]
        + [(p.extra or {}).get(f.field_key) for f in fields]
        for p in parts
    ]
    return xlsx_response(write_xlsx("Part Master", headers, rows), "part_master.xlsx")


@router.post("/import", dependencies=[Depends(MASTER_WRITE)])
async def import_parts(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    content = await file.read()
    fields = list_fields(db, "part", active_only=True)
    columns = dict(IMPORT_COLUMNS)
    for f in fields:
        columns[f"x:{f.field_key}"] = [f.label]
    rows = read_table(file.filename or "", content, columns, "part_no")

    created = updated = unchanged = 0
    errors: list[dict] = []
    seen: dict[str, int] = {}
    new_parts: list[str] = []
    changed_parts: list[dict] = []
    for row_no, rec in rows:
        try:
            part_no = check_code(text(rec.get("part_no")), "Part No.")
            key = key_of(part_no)
            if key in seen:
                raise Invalid(f"Part No. {part_no} appears twice in the file (also row {seen[key]})")
            seen[key] = row_no
            data = {}
            for field in ("part_name", "description", "category", "unit", "status"):
                value = text(rec.get(field))
                if value:
                    data[field] = value
            if "unit" in data:
                data["unit"] = normalize_unit(data["unit"])
            if "status" in data:
                status = data["status"].capitalize()
                if status not in (ACTIVE, INACTIVE):
                    raise Invalid(f"Status must be Active or Inactive (got '{data['status']}')")
                data["status"] = status
            if text(rec.get("source")):
                data["source"] = clean_source(text(rec.get("source")))
            if text(rec.get("lead_days")):
                data["lead_days"] = clean_lead_days(text(rec.get("lead_days")))
            extra = {k[2:]: v for k, v in rec.items() if k.startswith("x:") and v not in (None, "")}

            existing = masters.find_part_by_no(db, part_no)
            if existing is None:
                missing = [LABELS[f] for f in ("part_name", "unit", "category") if not data.get(f)]
                if missing:
                    raise Invalid(f"New part {part_no} needs {', '.join(missing)}")
                masters.create_part(db, part_no=part_no, extra=extra, **data)
                created += 1
                new_parts.append(part_no)
            else:
                changes = {k: v for k, v in data.items() if getattr(existing, k) != v}
                if existing.part_no != part_no:
                    changes["part_no"] = part_no
                new_extra = {**(existing.extra or {}), **extra}
                if changes or new_extra != (existing.extra or {}):
                    if extra:
                        changes["extra"] = extra
                    before = trail.snapshot(existing, PART_FIELDS)
                    masters.update_part(db, existing, changes)
                    updated += 1
                    changed_parts.append({"part_no": existing.part_no, "changed": trail.changed(before, existing)})
                else:
                    unchanged += 1
        except AppError as exc:
            errors.append({"row": row_no, "message": exc.message})

    if dry_run or errors:
        db.rollback()
    else:
        audit.log(db, "part.import", f"Imported Part Master file '{file.filename}': {created} new, {updated} updated, "
                  f"{unchanged} unchanged", details={"file": file.filename, "rows": len(rows), "created": created,
                                                    "updated": updated, "unchanged": unchanged,
                                                    "new_parts": new_parts, "changed_parts": changed_parts})
        db.commit()
    return import_result(
        dry_run=dry_run, total=len(rows), errors=errors, created=created, updated=updated, unchanged=unchanged
    )


@router.get("/{part_id}", dependencies=[Depends(ANYONE)])
def get_part(part_id: int, user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    money = sees_money(user)
    part = masters.get_part(db, part_id)
    in_use = masters.part_in_use(db, part.id)
    used_in = db.execute(
        select(ItemLine, Item)
        .join(Item, ItemLine.item_id == Item.id)
        .options(selectinload(Item.part))
        .where(ItemLine.part_id == part.id)
        .order_by(Item.id, ItemLine.sr_no)
    ).all()
    txns = db.execute(
        select(StockTransaction)
        .options(selectinload(StockTransaction.part))
        .where(StockTransaction.part_id == part.id)
        .order_by(StockTransaction.id.desc())
        .limit(10)
    ).scalars()
    as_item = db.execute(select(Item.id).where(Item.part_id == part.id)).scalar_one_or_none()
    return {
        **part_out(part, part.inventory, in_use, money=money),
        "inventory": inventory_row(part, part.inventory, money=money),
        "used_in": [
            {
                "item_id": item.id,
                "item_code": item.part.part_no,
                "item_name": item.part.part_name,
                "sr_no": line.sr_no,
                "qty": float(line.qty),
                "line_status": line.status,
            }
            for line, item in used_in
        ],
        "transactions": [txn_out(t, money=money) for t in txns],
        "item_id": as_item,
    }


@router.put("/{part_id}", dependencies=[Depends(MASTER_WRITE)])
def update_part(part_id: int, body: PartIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    part = masters.get_part(db, part_id)
    before = trail.snapshot(part, PART_FIELDS)
    data = body.model_dump()
    for name in OPTIONAL:
        if name not in body.model_fields_set:
            data.pop(name)
    data["unit"] = normalize_unit(data["unit"])
    masters.update_part(db, part, data)
    diff = trail.changed(before, part)
    audit.log(db, "part.update", f"Edited part {part.part_no}: {trail.changed_text(diff, LABELS_ALL)}",
              entity_id=part.id, details={"changed": diff})
    db.commit()
    return part_out(part, part.inventory, masters.part_in_use(db, part.id), money=True)  # Owner and Accounts only


@router.post("/{part_id}/status", dependencies=[Depends(MASTER_WRITE)])
def set_part_status(part_id: int, body: StatusIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    part = masters.get_part(db, part_id)
    old = part.status
    part.status = body.status
    audit.log(db, "part.status", f"Part {part.part_no}: {old} -> {body.status}", entity_id=part.id,
              details={"status": [old, body.status]})
    db.commit()
    return part_out(part, part.inventory, masters.part_in_use(db, part.id), money=True)  # Owner and Accounts only


@router.delete("/{part_id}", status_code=204, dependencies=[Depends(MASTER_WRITE)])
def delete_part(part_id: int, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    part = masters.get_part(db, part_id)
    details = trail.snapshot(part, PART_FIELDS)
    masters.delete_part(db, part)
    audit.log(db, "part.delete", f"Deleted part {details['part_no']} · {details['part_name']}", entity_id=part_id,
              details=details)
    db.commit()
