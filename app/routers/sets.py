"""Sets API: items built together (e.g. 1 LH + 1 RH hatrack) and "Record a set"."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..permissions import MASTER_READ, MASTER_WRITE, PRODUCTION
from ..database import get_db, get_write_db
from ..models import ACTIVE
from ..schemas import SetCheckIn, SetIn, SetRecordIn, StatusIn
from ..serializers import production_out, set_out
from ..services import sets
from ._common import today
from .production import _load as load_production

router = APIRouter(prefix="/api/sets", tags=["Sets"])


def _lines(body: SetIn) -> list[dict]:
    return [{"item_id": line.item_id, "qty": line.qty} for line in body.lines]


@router.get("", dependencies=[Depends(MASTER_READ)])
def list_sets(db: Session = Depends(get_db)):
    used = sets.used_set_ids(db)
    result = [set_out(s, used=s.id in used) for s in sets.list_all(db)]
    return sorted(result, key=lambda s: (s["status"] != ACTIVE, s["code"].upper()))


@router.get("/{set_id}", dependencies=[Depends(MASTER_READ)])
def get_set(set_id: int, db: Session = Depends(get_db)):
    return set_out(sets.load(db, set_id), used=sets.is_used(db, set_id))


@router.post("", status_code=201, dependencies=[Depends(MASTER_WRITE)])
def create_set(body: SetIn, db: Session = Depends(get_write_db)):
    item_set = sets.create(db, code=body.code, name=body.name, notes=body.notes, lines=_lines(body))
    db.commit()
    return set_out(sets.load(db, item_set.id))


@router.put("/{set_id}", dependencies=[Depends(MASTER_WRITE)])
def update_set(set_id: int, body: SetIn, db: Session = Depends(get_write_db)):
    item_set = sets.update(db, sets.load(db, set_id), code=body.code, name=body.name, notes=body.notes, lines=_lines(body))
    db.commit()
    return set_out(sets.load(db, item_set.id), used=sets.is_used(db, set_id))


@router.post("/{set_id}/status", dependencies=[Depends(MASTER_WRITE)])
def set_status(set_id: int, body: StatusIn, db: Session = Depends(get_write_db)):
    item_set = sets.load(db, set_id)
    item_set.status = body.status
    db.commit()
    return set_out(sets.load(db, set_id), used=sets.is_used(db, set_id))


@router.delete("/{set_id}", status_code=204, dependencies=[Depends(MASTER_WRITE)])
def delete_set(set_id: int, db: Session = Depends(get_write_db)):
    sets.delete(db, sets.load(db, set_id))
    db.commit()


@router.post("/{set_id}/check", dependencies=[Depends(PRODUCTION)])
def check(set_id: int, body: SetCheckIn, db: Session = Depends(get_db)):
    return sets.requirements(db, set_id, body.count)


@router.post("/{set_id}/record", status_code=201, dependencies=[Depends(PRODUCTION)])
def record(set_id: int, body: SetRecordIn, db: Session = Depends(get_write_db)):
    item_set, orders = sets.record(db, set_id=set_id, count=body.count, doc_date=body.doc_date or today(), note=body.note)
    db.commit()
    return {
        "set_id": item_set.id,
        "set_code": item_set.code,
        "set_name": item_set.name,
        "count": body.count,
        "orders": [production_out(load_production(db, o.id), with_lines=True) for o in orders],
    }
