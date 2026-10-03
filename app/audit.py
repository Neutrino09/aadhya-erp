"""The audit trail: who did what, and when.

Every route that changes data takes `audit: Audit = Depends(auditor)` and calls
`audit.log(db, "<area>.<action>", "<what happened, in plain words>", ...)` before db.commit(),
so the record is saved in the same transaction as the change: never one without the other.
A test fails for any changing route without the auditor. The app never changes or deletes rows,
and the database refuses it too (migration 0005); see docs/DECISIONS.md for what that does and
doesn't protect against.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional

from fastapi import Request
from sqlalchemy.orm import Session

from .models import AuditEntry, utcnow
from .permissions import CurrentUser
from .services.common import q2, q4

AREAS = {
    "stock": "Stock",
    "production": "Production",
    "sale": "Sales",
    "part": "Part Master",
    "party": "Parties",
    "item": "Item Master Data",
    "set": "Sets",
    "user": "Users",
    "login": "Logins",
    "settings": "Settings",
    "system": "System",  # done on the server itself: backup restores, starter data
}

SERVER = "server"  # the name recorded for changes made on the server itself (python -m app.create_owner)


def jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):  # kept as text, exactly ("12.5", not 12.5000 or a float)
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def qty(value: Any) -> str:
    """12, 2.5, 0.125: a quantity without trailing zeros, Indian grouping for large ones."""
    d = Decimal(str(value))
    whole, _, frac = format(d, "f").partition(".")
    frac = frac.rstrip("0")
    return indian(whole) + (f".{frac}" if frac else "")


def money(value: Any) -> str:
    """An amount: Rs 1,23,456.50 (rounded like the rest of the app: half up)."""
    whole, _, frac = format(q2(value), "f").partition(".")
    return f"Rs {indian(whole)}.{frac}"


def rate(value: Any) -> str:
    """A rate, exactly as stored (up to 4 decimals): Rs 155.5, Rs 0.0625, Rs 1,200."""
    return f"Rs {qty(q4(value))}"


def day(value: date) -> str:
    """03 Oct 2026"""
    return value.strftime("%d %b %Y")


def indian(whole: str) -> str:
    sign = "-" if whole.startswith("-") else ""
    digits = whole.lstrip("-")
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups + [tail])


def snapshot(obj: Any, fields: tuple[str, ...]) -> dict:
    return {f: jsonable(getattr(obj, f)) for f in fields}


def changed(before: dict, obj: Any) -> dict:
    """{field: [old, new]} for the fields that changed since snapshot()."""
    after = snapshot(obj, tuple(before))
    return {f: [before[f], after[f]] for f in before if before[f] != after[f]}


def changed_text(diff: dict, labels: Optional[dict] = None) -> str:
    """'Part Name: Air Vent -> Air Vent 2; Unit: Nos -> Kg' (or 'no change')."""
    if not diff:
        return "no change"
    labels = labels or {}
    return "; ".join(f"{labels.get(f, f.replace('_', ' '))}: {_short(old)} -> {_short(new)}" for f, (old, new) in diff.items())


def _short(value: Any) -> str:
    if value in (None, ""):
        return "(empty)"
    text = value if isinstance(value, str) else str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def write(
    db: Session, *, action: str, summary: str, user_id: Optional[int], username: str, role: str = "",
    ip: str = "", entity_id: Optional[int] = None, details: Optional[dict] = None,
) -> AuditEntry:
    area = action.split(".", 1)[0]
    if area not in AREAS:
        raise ValueError(f"unknown audit area in '{action}'")
    entry = AuditEntry(
        at=utcnow(), user_id=user_id, username=username[:40], role=role[:20], area=area, action=action[:40],
        entity_id=entity_id, summary=summary, details=jsonable(details or {}), ip=(ip or "")[:64],
    )
    db.add(entry)
    return entry


class Audit:
    """The recorder for one request: knows who is asking and from where."""

    def __init__(self, user: Optional[CurrentUser], ip: str):
        self.user = user
        self.ip = ip

    def log(self, db: Session, action: str, summary: str, *, entity_id: Optional[int] = None,
            details: Optional[dict] = None) -> AuditEntry:
        u = self.user
        return write(
            db, action=action, summary=summary, entity_id=entity_id, details=details, ip=self.ip,
            user_id=u.id if u else None, username=u.username if u else SERVER, role=u.role if u else "",
        )


def auditor(request: Request) -> Audit:
    return Audit(getattr(request.state, "user", None), request.client.host if request.client else "")


auditor.writes_audit = True  # read by the test that checks every changing route records itself


def entry_out(e: AuditEntry) -> dict:
    from .auth import aware

    return {
        "id": e.id,
        "at": aware(e.at).isoformat(),
        "user_id": e.user_id,
        "username": e.username,
        "role": e.role,
        "area": e.area,
        "area_label": AREAS.get(e.area, e.area),
        "action": e.action,
        "entity_id": e.entity_id,
        "summary": e.summary,
        "details": e.details or {},
        "ip": e.ip,
    }
