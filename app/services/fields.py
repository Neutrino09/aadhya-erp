"""Custom columns that users add from the app (stored in each record's `extra`)."""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import CustomField
from .common import Conflict, Invalid, NotFound

ENTITIES = {"part": "Part Master", "party": "Party Master", "item_line": "Item Master Data"}
FIELD_TYPES = {"text": "Text", "number": "Number", "date": "Date"}

# Built-in column labels per entity; a custom column can't reuse them.
BUILT_IN_LABELS = {
    "part": {"part no", "part name", "description", "category", "unit", "status", "stock",
             # source and delivery days (migration 0007), with every header the Part Master import reads for them
             "source", "delivery days", "delivery time (days)", "lead days", "lead time", "lead time (days)"},
    "party": {"party code", "party name", "party type", "contact person", "phone number", "phone", "email", "status"},
    "item_line": {
        "sr no", "part no", "component name", "material", "qty", "unit", "rate/nos", "rate", "cost", "remark", "status",
    },
}


def slugify(label: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")
    return (slug or "field")[:50]


def list_fields(db: Session, entity: str, *, active_only: bool = False) -> list[CustomField]:
    if entity not in ENTITIES:
        raise Invalid("Unknown record type")
    stmt = select(CustomField).where(CustomField.entity == entity)
    if active_only:
        stmt = stmt.where(CustomField.active.is_(True))
    return list(db.execute(stmt.order_by(CustomField.sort_order, CustomField.id)).scalars())


def create_field(db: Session, *, entity: str, label: str, field_type: str) -> CustomField:
    if entity not in ENTITIES:
        raise Invalid("Unknown record type")
    label = re.sub(r"\s+", " ", (label or "").strip())
    if not label:
        raise Invalid("Enter a column name")
    if len(label) > 80:
        raise Invalid("Column name is too long (80 characters max)")
    if field_type not in FIELD_TYPES:
        raise Invalid("Column type must be Text, Number or Date")
    normalized = label.lower().replace(".", "").strip()
    if normalized in BUILT_IN_LABELS[entity]:
        raise Conflict(f"'{label}' is already a standard column")
    existing = list_fields(db, entity)
    if any(f.label.lower() == label.lower() for f in existing):
        raise Conflict(f"A column called '{label}' already exists")
    base = slugify(label)
    keys = {f.field_key for f in existing}
    key, n = base, 2
    while key in keys:
        key, n = f"{base}_{n}", n + 1
    field = CustomField(
        entity=entity,
        field_key=key,
        label=label,
        field_type=field_type,
        sort_order=(max((f.sort_order for f in existing), default=0) + 1),
        active=True,
    )
    db.add(field)
    db.flush()
    return field


def update_field(
    db: Session, field_id: int, *, label: Optional[str] = None, active: Optional[bool] = None,
    sort_order: Optional[int] = None,
) -> CustomField:
    field = db.get(CustomField, field_id)
    if field is None:
        raise NotFound("Column not found")
    if label is not None:
        label = re.sub(r"\s+", " ", label.strip())
        if not label:
            raise Invalid("Enter a column name")
        others = [f for f in list_fields(db, field.entity) if f.id != field.id]
        if any(f.label.lower() == label.lower() for f in others):
            raise Conflict(f"A column called '{label}' already exists")
        if label.lower().replace(".", "") in BUILT_IN_LABELS[field.entity]:
            raise Conflict(f"'{label}' is already a standard column")
        field.label = label
    if active is not None:
        field.active = active
    if sort_order is not None:
        field.sort_order = sort_order
    db.flush()
    return field


def _coerce(field: CustomField, value: Any) -> Any:
    if field.field_type == "number":
        try:
            number = float(str(value).replace(",", "").strip())
        except ValueError as exc:
            raise Invalid(f"{field.label} must be a number") from exc
        return int(number) if number.is_integer() else number
    if field.field_type == "date":
        if isinstance(value, date):
            return value.isoformat()
        text = str(value).strip()[:10]
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError as exc:
            raise Invalid(f"{field.label} must be a date (YYYY-MM-DD)") from exc
    return str(value).strip()[:500]


def clean_extra(
    db: Session, entity: str, incoming: Optional[dict[str, Any]], existing: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    """Validate custom column values. Values of hidden columns are kept untouched."""
    fields = {f.field_key: f for f in list_fields(db, entity, active_only=True)}
    result = dict(existing or {})
    for key, value in (incoming or {}).items():
        field = fields.get(key)
        if field is None:
            continue
        if value is None or (isinstance(value, str) and not value.strip()):
            result.pop(key, None)
            continue
        result[key] = _coerce(field, value)
    return result


def field_out(field: CustomField) -> dict[str, Any]:
    return {
        "id": field.id,
        "entity": field.entity,
        "key": field.field_key,
        "label": field.label,
        "type": field.field_type,
        "sort_order": field.sort_order,
        "active": field.active,
    }
