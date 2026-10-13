"""Party Master API (customers, suppliers and other business parties)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import OWNER
from ..permissions import NotAllowed, PARTIES, CurrentUser, current_user
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ACTIVE, INACTIVE, Party
from ..schemas import EMAIL_RE, PHONE_RE, PartyIn, StatusIn
from ..serializers import party_out
from ..services import masters
from ..services.common import AppError, Invalid, key_of
from ..services.party_rules import BANK_FIELDS, DETAIL_FIELDS, clean_details, state_code_from_name, state_name
from ..services.fields import list_fields
from ..services.tabular import read_table, text, write_xlsx
from ._common import check_code, import_result, xlsx_response

router = APIRouter(prefix="/api/parties", tags=["Party Master"])

PARTY_FIELDS = ("party_code", "party_name", "party_type", "contact_person", "phone", "email", "status", "extra") + DETAIL_FIELDS
PARTY_LABELS = {"party_code": "Party Code", "party_name": "Party Name", "party_type": "Party Type",
                "contact_person": "Contact Person", "phone": "Phone", "email": "Email", "status": "Status",
                "extra": "Extra columns", "gstin": "GSTIN", "pan": "PAN", "state_code": "State",
                "msme_category": "MSME category", "udyam_no": "Udyam number", "address": "Address", "city": "City",
                "pincode": "Pincode", "payment_days": "Payment days", "payment_terms": "Payment terms",
                "bank_account_name": "Account holder", "bank_name": "Bank name", "bank_account_no": "Bank account number",
                "bank_ifsc": "IFSC", "bank_branch": "Bank branch"}
BANK_MESSAGE = "Only the owner can change bank details."


def _mask(value) -> str:
    """The audit trail is kept forever and can't be edited, so it never holds a full account number."""
    text_ = str(value or "")
    return "" if not text_ else "\u2022\u2022\u2022\u2022" + text_[-4:]


def _for_audit(values: dict) -> dict:
    return {k: (_mask(v) if k == "bank_account_no" else v) for k, v in values.items()}


def _for_audit_diff(diff: dict) -> dict:
    return {f: ([_mask(old), _mask(new)] if f == "bank_account_no" else [old, new]) for f, (old, new) in diff.items()}


def _check_bank_rights(user: CurrentUser, party, given: dict) -> None:
    """Bank details can be changed by the owner only. Sending them back unchanged (a form that shows them) is fine."""
    if user.role == OWNER or not any(f in given for f in BANK_FIELDS):
        return
    current = masters.party_details(party)
    try:
        cleaned = clean_details({f: given[f] for f in BANK_FIELDS if f in given}, current)
    except Invalid:  # the stored details are valid, so values that aren't valid are a change
        raise NotAllowed(BANK_MESSAGE) from None
    if any((cleaned[f] or "") != (current.get(f) or "") for f in cleaned if f in BANK_FIELDS):
        raise NotAllowed(BANK_MESSAGE)


def _detail_data(body: PartyIn, *, new: bool) -> dict:
    """The detail fields of a request. A new party takes all (empty if left out); an edit takes only what was sent."""
    return {f: getattr(body, f) for f in DETAIL_FIELDS if new or f in body.model_fields_set}

IMPORT_COLUMNS = {
    "gstin": ["GSTIN", "GST No", "GST Number", "GSTIN/UIN"],
    "pan": ["PAN", "PAN No"],
    "state": ["State"],
    "state_code": ["State Code"],
    "msme_category": ["MSME", "MSME Category"],
    "udyam_no": ["Udyam No", "Udyam Number", "Udyam"],
    "address": ["Address"],
    "city": ["City"],
    "pincode": ["Pincode", "Pin Code", "PIN", "Zip"],
    "payment_days": ["Payment Days", "Credit Days", "Payment Terms (Days)"],
    "payment_terms": ["Payment Terms"],
    "bank_account_name": ["Account Holder", "Bank Account Name"],
    "bank_name": ["Bank", "Bank Name"],
    "bank_account_no": ["Account No", "Account Number", "Bank Account No", "Bank Account Number"],
    "bank_ifsc": ["IFSC", "IFSC Code"],
    "bank_branch": ["Branch", "Bank Branch"],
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
def create_party(
    body: PartyIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    data = {**body.model_dump(exclude=set(DETAIL_FIELDS)), **_detail_data(body, new=True)}
    _check_bank_rights(user, None, data)
    party = masters.create_party(db, data)
    audit.log(db, "party.create", f"Created party {party.party_code} · {party.party_name} ({party.party_type})",
              entity_id=party.id, details=_for_audit(trail.snapshot(party, PARTY_FIELDS)))
    db.commit()
    return party_out(party, False)


@router.get("/export", dependencies=[Depends(PARTIES)])
def export_parties(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    fields = list_fields(db, "party", active_only=True)
    owner = user.role == OWNER  # bank details are in the owner's file only
    headers = [
        ("Party Code", 14, "text"),
        ("Party Name", 36, "text"),
        ("Party Type", 18, "text"),
        ("Contact Person", 22, "text"),
        ("Phone Number", 16, "text"),
        ("Email", 28, "text"),
        ("Status", 10, "text"),
        ("GSTIN", 18, "text"),
        ("PAN", 12, "text"),
        ("State", 22, "text"),
        ("MSME Category", 14, "text"),
        ("Udyam Number", 22, "text"),
        ("Address", 40, "text"),
        ("City", 16, "text"),
        ("Pincode", 10, "text"),
        ("Payment Days", 13, "text"),
        ("Payment Terms", 24, "text"),
        *([("Account Holder", 24, "text"), ("Bank Name", 22, "text"), ("Account Number", 20, "text"),
           ("IFSC", 13, "text"), ("Bank Branch", 20, "text")] if owner else []),
    ] + [(f.label, 18, f.field_type) for f in fields]
    parties = db.execute(select(Party).order_by(Party.party_code_key)).scalars()
    rows = [
        [p.party_code, p.party_name, p.party_type, p.contact_person, p.phone, p.email, p.status, p.gstin or None,
         p.pan or None, state_name(p.state_code) or None, p.msme_category or None, p.udyam_no or None,
         p.address or None, p.city or None, p.pincode or None, p.payment_days, p.payment_terms or None]
        + ([p.bank_account_name or None, p.bank_name or None, p.bank_account_no or None, p.bank_ifsc or None,
            p.bank_branch or None] if owner else [])
        + [(p.extra or {}).get(f.field_key) for f in fields]
        for p in parties
    ]
    return xlsx_response(write_xlsx("Party Master", headers, rows), "party_master.xlsx")


@router.post("/import", dependencies=[Depends(PARTIES)])
async def import_parties(
    file: UploadFile = File(...),
    dry_run: bool = Query(True),
    user: CurrentUser = Depends(current_user),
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
        savepoint = db.begin_nested()  # a row that fails (even in the database, e.g. a GSTIN taken at the same moment) undoes only itself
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
            for field in DETAIL_FIELDS:
                raw = rec.get(field)
                value = text(raw)
                if field == "bank_account_no" and isinstance(raw, (int, float)) and not isinstance(raw, bool) \
                        and (float(raw) != int(raw) or len(value) > 15):
                    # Excel keeps only 15 digits of a number: a longer account number typed as a number has already lost its last digits
                    raise Invalid("Account number looks like a number in Excel, which can change long numbers. "
                                  "Format the Account Number column as Text and type it again")
                if value:
                    data[field] = value
            if text(rec.get("state")) and not data.get("state_code"):
                found = state_code_from_name(text(rec.get("state")))
                if not found:
                    raise Invalid(f"State '{text(rec.get('state'))}' isn't a GST state or union territory")
                data["state_code"] = found
            _check_bank_rights(user, existing, data)
            if existing is None:
                missing = [label for f, label in (("party_name", "Party Name"), ("party_type", "Party Type"))
                           if not data.get(f)]
                if missing:
                    raise Invalid(f"New party {code} needs {', '.join(missing)}")
                masters.create_party(db, {**data, "extra": extra})
                created += 1
                new_parties.append(code)
            else:
                given = {f: data[f] for f in DETAIL_FIELDS if f in data}
                if given:  # compare as they would be stored (GSTIN in capitals, ...), and check them now
                    data.update(clean_details(given, masters.party_details(existing)))
                changes = {k: v for k, v in data.items() if getattr(existing, k) != v}
                if changes or extra:
                    if extra:
                        changes["extra"] = extra
                    before = trail.snapshot(existing, PARTY_FIELDS)
                    masters.update_party(db, existing, changes)
                    updated += 1
                    changed_parties.append({"party_code": existing.party_code,
                                            "changed": _for_audit_diff(trail.changed(before, existing))})
                else:
                    unchanged += 1
            savepoint.commit()
        except AppError as exc:
            if savepoint.is_active:
                savepoint.rollback()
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
def update_party(
    party_id: int, body: PartyIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    party = masters.get_party(db, party_id)
    data = {**body.model_dump(exclude=set(DETAIL_FIELDS)), **_detail_data(body, new=False)}
    _check_bank_rights(user, party, data)
    before = trail.snapshot(party, PARTY_FIELDS)
    masters.update_party(db, party, data)
    diff = _for_audit_diff(trail.changed(before, party))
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
    details = _for_audit(trail.snapshot(party, PARTY_FIELDS))
    masters.delete_party(db, party)
    audit.log(db, "party.delete", f"Deleted party {details['party_code']} · {details['party_name']}",
              entity_id=party_id, details=details)
    db.commit()
