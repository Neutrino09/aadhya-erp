"""Party Master API (customers, suppliers and other business parties)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..permissions import PARTIES
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ACTIVE, INACTIVE, Party
from ..schemas import EMAIL_RE, PHONE_RE, PartyIn, StatusIn
from ..serializers import party_out
from ..services import masters
from ..services.common import AppError, Invalid, key_of
from ..services.fields import list_fields
from ..services.tabular import read_table, text, write_xlsx
from ._common import check_code, import_result, xlsx_response

router = APIRouter(prefix="/api/parties", tags=["Party Master"])

PARTY_FIELDS = ("party_code", "party_name", "party_type", "contact_person", "phone", "email", "status", "extra")
PARTY_LABELS = {"party_code": "Party Code", "party_name": "Party Name", "party_type": "Party Type",
                "contact_person": "Contact Person", "phone": "Phone", "email": "Email", "status": "Status",
                "extra": "Extra columns"}

IMPORT_COLUMNS = {
    "party_code": ["Party Code", "Code", "Customer Code", "Vendor Code"],
    "party_name": ["Party Name", "Name", "Customer Name", "Vendor Name", "Customer/Vendor Name"],
    "party_type": ["Party Type", "Type"],
    "contact_person": ["Contact Person", "Contact"],
    "phone": ["Phone Number", "Phone", "Mobile", "Contact Number"],
    "email": ["Email", "E-mail", "Email ID"],
    "status": ["Status"],
}


@router.get("", dependencies=[Depends(PARTIES)])
def list_parties(db: Session = Depends(get_db)):
    used = masters.used_party_ids(db)
    parties = db.execute(select(Party).order_by(Party.party_code_key)).scalars()
    return [party_out(p, p.id in used) for p in parties]


@router.post("", status_code=201, dependencies=[Depends(PARTIES)])
def create_party(body: PartyIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    party = masters.create_party(db, body.model_dump())
    audit.log(db, "party.create", f"Created party {party.party_code} · {party.party_name} ({party.party_type})",
              entity_id=party.id, details=trail.snapshot(party, PARTY_FIELDS))
    db.commit()
    return party_out(party, False)


@router.get("/export", dependencies=[Depends(PARTIES)])
def export_parties(db: Session = Depends(get_db)):
    fields = list_fields(db, "party", active_only=True)
    headers = [
        ("Party Code", 14, "text"),
        ("Party Name", 36, "text"),
        ("Party Type", 18, "text"),
        ("Contact Person", 22, "text"),
        ("Phone Number", 16, "text"),
        ("Email", 28, "text"),
        ("Status", 10, "text"),
    ] + [(f.label, 18, f.field_type) for f in fields]
    parties = db.execute(select(Party).order_by(Party.party_code_key)).scalars()
    rows = [
        [p.party_code, p.party_name, p.party_type, p.contact_person, p.phone, p.email, p.status]
        + [(p.extra or {}).get(f.field_key) for f in fields]
        for p in parties
    ]
    return xlsx_response(write_xlsx("Party Master", headers, rows), "party_master.xlsx")


@router.post("/import", dependencies=[Depends(PARTIES)])
async def import_parties(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    content = await file.read()
    fields = list_fields(db, "party", active_only=True)
    columns = dict(IMPORT_COLUMNS)
    for f in fields:
        columns[f"x:{f.field_key}"] = [f.label]
    rows = read_table(file.filename or "", content, columns, "party_code")

    created = updated = unchanged = 0
    errors: list[dict] = []
    seen: dict[str, int] = {}
    new_parties: list[str] = []
    changed_parties: list[dict] = []
    for row_no, rec in rows:
        try:
            code = check_code(text(rec.get("party_code")), "Party Code")
            key = key_of(code)
            if key in seen:
                raise Invalid(f"Party Code {code} appears twice in the file (also row {seen[key]})")
            seen[key] = row_no
            data = {"party_code": code}
            for field in ("party_name", "party_type", "contact_person", "phone", "email", "status"):
                value = text(rec.get(field))
                if value:
                    data[field] = value
            if data.get("email") and not EMAIL_RE.match(data["email"]):
                raise Invalid(f"Email '{data['email']}' doesn't look right")
            if data.get("phone") and not PHONE_RE.match(data["phone"]):
                raise Invalid(f"Phone Number '{data['phone']}' doesn't look right")
            if "status" in data:
                status = data["status"].capitalize()
                if status not in (ACTIVE, INACTIVE):
                    raise Invalid("Status must be Active or Inactive")
                data["status"] = status
            extra = {k[2:]: v for k, v in rec.items() if k.startswith("x:") and v not in (None, "")}
            existing = masters.find_party_by_code(db, code)
            if existing is None:
                missing = [label for f, label in (("party_name", "Party Name"), ("party_type", "Party Type"))
                           if not data.get(f)]
                if missing:
                    raise Invalid(f"New party {code} needs {', '.join(missing)}")
                masters.create_party(db, {**data, "extra": extra})
                created += 1
                new_parties.append(code)
            else:
                changes = {k: v for k, v in data.items() if getattr(existing, k) != v}
                if changes or extra:
                    if extra:
                        changes["extra"] = extra
                    before = trail.snapshot(existing, PARTY_FIELDS)
                    masters.update_party(db, existing, changes)
                    updated += 1
                    changed_parties.append({"party_code": existing.party_code, "changed": trail.changed(before, existing)})
                else:
                    unchanged += 1
        except AppError as exc:
            errors.append({"row": row_no, "message": exc.message})

    if dry_run or errors:
        db.rollback()
    else:
        audit.log(db, "party.import", f"Imported Party Master file '{file.filename}': {created} new, {updated} updated, "
                  f"{unchanged} unchanged", details={"file": file.filename, "rows": len(rows), "created": created,
                                                    "updated": updated, "unchanged": unchanged,
                                                    "new_parties": new_parties, "changed_parties": changed_parties})
        db.commit()
    return import_result(
        dry_run=dry_run, total=len(rows), errors=errors, created=created, updated=updated, unchanged=unchanged
    )


@router.get("/{party_id}", dependencies=[Depends(PARTIES)])
def get_party(party_id: int, db: Session = Depends(get_db)):
    party = masters.get_party(db, party_id)
    return party_out(party, party.id in masters.used_party_ids(db))


@router.put("/{party_id}", dependencies=[Depends(PARTIES)])
def update_party(party_id: int, body: PartyIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    party = masters.get_party(db, party_id)
    before = trail.snapshot(party, PARTY_FIELDS)
    masters.update_party(db, party, body.model_dump())
    diff = trail.changed(before, party)
    audit.log(db, "party.update", f"Edited party {party.party_code}: {trail.changed_text(diff, PARTY_LABELS)}",
              entity_id=party.id, details={"changed": diff})
    db.commit()
    return party_out(party, party.id in masters.used_party_ids(db))


@router.post("/{party_id}/status", dependencies=[Depends(PARTIES)])
def set_party_status(party_id: int, body: StatusIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    party = masters.get_party(db, party_id)
    old = party.status
    party.status = body.status
    audit.log(db, "party.status", f"Party {party.party_code}: {old} -> {body.status}", entity_id=party.id,
              details={"status": [old, body.status]})
    db.commit()
    return party_out(party, party.id in masters.used_party_ids(db))


@router.delete("/{party_id}", status_code=204, dependencies=[Depends(PARTIES)])
def delete_party(party_id: int, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    party = masters.get_party(db, party_id)
    details = trail.snapshot(party, PARTY_FIELDS)
    masters.delete_party(db, party)
    audit.log(db, "party.delete", f"Deleted party {details['party_code']} · {details['party_name']}",
              entity_id=party_id, details=details)
    db.commit()
