"""Dashboard, custom columns and reference lists."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..config import settings
from ..database import get_db, get_write_db
from ..models import Part
from ..schemas import FieldIn, FieldUpdate
from ..services import dashboard
from ..services.fields import ENTITIES, create_field, field_out, list_fields, update_field
from ..services.inventory import TXN_LABELS
from ..services.masters import DEFAULT_CATEGORIES, DEFAULT_UNITS, PARTY_TYPES

router = APIRouter(prefix="/api", tags=["General"])


@router.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    used_categories = [c for (c,) in db.execute(select(Part.category).distinct()) if c]
    used_units = [u for (u,) in db.execute(select(Part.unit).distinct()) if u]
    categories = list(dict.fromkeys(DEFAULT_CATEGORIES + sorted(used_categories)))
    units = list(dict.fromkeys(DEFAULT_UNITS + sorted(used_units)))
    return {
        "company": settings.company_name,
        "version": __version__,
        "units": units,
        "categories": categories,
        "party_types": PARTY_TYPES,
        "txn_types": TXN_LABELS,
        "entities": ENTITIES,
    }


@router.get("/dashboard")
def get_dashboard(db: Session = Depends(get_db)):
    return dashboard.build(db)


@router.get("/fields")
def get_fields(entity: str = Query(...), db: Session = Depends(get_db)):
    return [field_out(f) for f in list_fields(db, entity)]


@router.post("/fields", status_code=201)
def add_field(body: FieldIn, db: Session = Depends(get_write_db)):
    field = create_field(db, entity=body.entity, label=body.label, field_type=body.type)
    db.commit()
    return field_out(field)


@router.put("/fields/{field_id}")
def edit_field(field_id: int, body: FieldUpdate, db: Session = Depends(get_write_db)):
    field = update_field(db, field_id, label=body.label, active=body.active, sort_order=body.sort_order)
    db.commit()
    return field_out(field)
