"""Sets API: items built together (e.g. 1 LH + 1 RH hatrack) and "Record a set"."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..permissions import MASTER_READ, MASTER_WRITE, PRODUCTION, CurrentUser, current_user, sees_plan
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..services.common import q4
from ..models import ACTIVE
from ..schemas import SetCheckIn, SetIn, SetRecordIn, StatusIn
from ..serializers import production_out, set_out
from ..services import sets
from ._common import today
from .production import _load as load_production

router = APIRouter(prefix="/api/sets", tags=["Sets"])


def _lines(body: SetIn) -> list[dict]:
    return [{"item_id": line.item_id, "qty": line.qty} for line in body.lines]


SET_LABELS = {"code": "Code", "name": "Name", "notes": "Notes", "lines": "Items", "monthly_plan": "Sets a month"}


def _contents(db: Session, set_id: int) -> str:
    """'1 × AS-60110 + 1 × AS-60111'"""
    item_set = sets.load(db, set_id)
    return " + ".join(f"{trail.qty(line.qty)} × {line.item.part.part_no}" for line in item_set.lines)


@router.get("", dependencies=[Depends(MASTER_READ)])
def list_sets(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    used = sets.used_set_ids(db)
    result = [set_out(s, used=s.id in used, with_plan=sees_plan(user)) for s in sets.list_all(db)]
    return sorted(result, key=lambda s: (s["status"] != ACTIVE, s["code"].upper()))


@router.get("/{set_id}", dependencies=[Depends(MASTER_READ)])
def get_set(set_id: int, user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    return set_out(sets.load(db, set_id), used=sets.is_used(db, set_id), with_plan=sees_plan(user))


@router.post("", status_code=201, dependencies=[Depends(MASTER_WRITE)])
def create_set(body: SetIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item_set = sets.create(db, code=body.code, name=body.name, notes=body.notes, lines=_lines(body),
                           monthly_plan=body.monthly_plan)
    contents = _contents(db, item_set.id)
    audit.log(db, "set.create", f"Created set {item_set.code} · {item_set.name}: {contents}", entity_id=item_set.id,
              details={"code": item_set.code, "name": item_set.name, "lines": contents,
                       "monthly_plan": item_set.monthly_plan})
    db.commit()
    return set_out(sets.load(db, item_set.id), with_plan=True)  # Owner and Accounts only (MASTER_WRITE)


@router.put("/{set_id}", dependencies=[Depends(MASTER_WRITE)])
def update_set(set_id: int, body: SetIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    old = sets.load(db, set_id)
    before = {"code": old.code, "name": old.name, "notes": old.notes, "lines": _contents(db, set_id),
              "monthly_plan": trail.qty(old.monthly_plan)}
    item_set = sets.update(db, old, code=body.code, name=body.name, notes=body.notes, lines=_lines(body),
                           monthly_plan=body.monthly_plan)
    db.flush()
    after = {"code": item_set.code, "name": item_set.name, "notes": item_set.notes, "lines": _contents(db, set_id),
             "monthly_plan": trail.qty(item_set.monthly_plan)}
    diff = {k: [before[k], after[k]] for k in before if before[k] != after[k]}
    audit.log(db, "set.update", f"Edited set {item_set.code}: {trail.changed_text(diff, SET_LABELS)}",
              entity_id=item_set.id, details={"changed": diff})
    db.commit()
    return set_out(sets.load(db, item_set.id), used=sets.is_used(db, set_id), with_plan=True)


@router.post("/{set_id}/status", dependencies=[Depends(MASTER_WRITE)])
def set_status(set_id: int, body: StatusIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item_set = sets.load(db, set_id)
    old = item_set.status
    item_set.status = body.status
    audit.log(db, "set.status", f"Set {item_set.code}: {old} -> {body.status}", entity_id=item_set.id,
              details={"status": [old, body.status]})
    db.commit()
    return set_out(sets.load(db, set_id), used=sets.is_used(db, set_id), with_plan=True)


@router.delete("/{set_id}", status_code=204, dependencies=[Depends(MASTER_WRITE)])
def delete_set(set_id: int, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    item_set = sets.load(db, set_id)
    details = {"code": item_set.code, "name": item_set.name, "lines": _contents(db, set_id)}
    sets.delete(db, item_set)
    audit.log(db, "set.delete", f"Deleted set {details['code']} · {details['name']}", entity_id=set_id, details=details)
    db.commit()


@router.post("/{set_id}/check", dependencies=[Depends(PRODUCTION)])
def check(set_id: int, body: SetCheckIn, db: Session = Depends(get_db)):
    return sets.requirements(db, set_id, body.count)


@router.post("/{set_id}/record", status_code=201, dependencies=[Depends(PRODUCTION)])
def record(
    set_id: int, body: SetRecordIn, user: CurrentUser = Depends(current_user), audit: Audit = Depends(auditor),
    db: Session = Depends(get_write_db),
):
    doc_date = body.doc_date or today()
    item_set, orders = sets.record(db, set_id=set_id, count=body.count, doc_date=doc_date, note=body.note,
                                   recorded_by=user.full_name)
    made = ", ".join(f"{o.number} {trail.qty(o.qty)} × {o.part.part_no}" for o in orders)
    audit.log(db, "production.set", f"Recorded {trail.qty(body.count)} × {item_set.code} for {trail.day(doc_date)}: {made}",
              entity_id=item_set.id, details={"set": item_set.code, "count": q4(body.count), "doc_date": doc_date,
                                              "orders": [o.number for o in orders], "note": body.note})
    db.commit()
    return {
        "set_id": item_set.id,
        "set_code": item_set.code,
        "set_name": item_set.name,
        "count": body.count,
        "orders": [production_out(load_production(db, o.id), with_lines=True) for o in orders],
    }
