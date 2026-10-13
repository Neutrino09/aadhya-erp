"""Dashboard, custom columns and reference lists."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import __version__
from ..config import settings
from ..permissions import (
    ANYONE, MASTER_READ, NOT_ALLOWED, PARTIES, SETTINGS, CurrentUser, NotAllowed, current_user, sees_money,
)
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import CustomField, Part
from ..schemas import FieldIn, FieldUpdate
from ..services import dashboard
from ..services.fields import ENTITIES, create_field, field_out, list_fields, update_field
from ..services.inventory import TXN_LABELS
from ..services.masters import DEFAULT_CATEGORIES, DEFAULT_UNITS, PARTY_TYPES
from ..services.party_rules import MSME_CATEGORIES, STATES
from ..services.reorder import SOURCES

router = APIRouter(prefix="/api", tags=["General"])


@router.get("/health")
def health():
    return {"status": "ok", "version": __version__}


@router.get("/meta", dependencies=[Depends(ANYONE)])
def meta(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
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
        "txn_types": TXN_LABELS if sees_money(user) else {**TXN_LABELS, "SALE": "Dispatch"},
        "entities": ENTITIES,
        "sources": SOURCES,
        "states": [{"code": code, "name": name} for code, name in STATES.items()],  # not "value": that key is a money key
        "msme_categories": MSME_CATEGORIES,
    }


@router.get("/dashboard", dependencies=[Depends(ANYONE)])
def get_dashboard(user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    return dashboard.build(db, money=sees_money(user))


@router.get("/fields", dependencies=[Depends(ANYONE)])
def get_fields(entity: str = Query(...), user: CurrentUser = Depends(current_user), db: Session = Depends(get_db)):
    # the columns of a list are visible to whoever may see that list
    who = {"party": PARTIES, "item_line": MASTER_READ}.get(entity)
    if who is not None and user.role not in who.roles:
        raise NotAllowed(NOT_ALLOWED)
    if not sees_money(user):  # custom columns may hold prices; Floor and Viewer don't get them (see HIDDEN_KEYS)
        return []
    return [field_out(f) for f in list_fields(db, entity)]


FIELD_FIELDS = ("entity", "field_key", "label", "field_type", "active", "sort_order")


@router.post("/fields", status_code=201, dependencies=[Depends(SETTINGS)])
def add_field(body: FieldIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    field = create_field(db, entity=body.entity, label=body.label, field_type=body.type)
    db.flush()
    audit.log(db, "settings.column_add", f"Added column '{field.label}' ({field.field_type}) to {ENTITIES.get(field.entity, field.entity)}",
              entity_id=field.id, details=trail.snapshot(field, FIELD_FIELDS))
    db.commit()
    return field_out(field)


@router.put("/fields/{field_id}", dependencies=[Depends(SETTINGS)])
def edit_field(field_id: int, body: FieldUpdate, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    existing = db.get(CustomField, field_id)
    before = trail.snapshot(existing, FIELD_FIELDS) if existing else {}
    field = update_field(db, field_id, label=body.label, active=body.active, sort_order=body.sort_order)
    diff = trail.changed(before, field)
    audit.log(db, "settings.column_edit", f"Column '{field.label}' in {ENTITIES.get(field.entity, field.entity)}: "
              f"{trail.changed_text(diff, {'label': 'Name', 'active': 'Shown', 'sort_order': 'Order'})}",
              entity_id=field.id, details={"changed": diff})
    db.commit()
    return field_out(field)
