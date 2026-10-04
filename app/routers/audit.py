"""The audit trail (owner only): who did what, and when. Read-only: there is no way to change it."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..audit import AREAS, entry_out
from ..database import get_db
from ..models import AuditEntry
from ..permissions import AUDIT
from ..services.common import Invalid

router = APIRouter(prefix="/api/audit", tags=["Audit trail"])

IST = timezone(timedelta(hours=5, minutes=30))  # the dates people pick are Indian dates


def _utc_start(day: date) -> datetime:
    """Midnight of an Indian date, in UTC: times are stored in UTC, and SQLite compares them as plain text."""
    return datetime.combine(day, time.min, IST).astimezone(timezone.utc)


@router.get("", dependencies=[Depends(AUDIT)])
def list_entries(
    limit: int = Query(100, ge=1, le=500),
    before_id: Optional[int] = Query(None, ge=1, description="the next page: entries older than this one"),
    user_id: Optional[int] = None,
    area: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    q: str = Query("", max_length=100),
    db: Session = Depends(get_db),
):
    stmt = select(AuditEntry)
    if before_id:
        stmt = stmt.where(AuditEntry.id < before_id)
    if user_id:
        stmt = stmt.where(AuditEntry.user_id == user_id)
    if area:
        if area not in AREAS:
            raise Invalid("Unknown area")
        stmt = stmt.where(AuditEntry.area == area)
    if date_from:
        stmt = stmt.where(AuditEntry.at >= _utc_start(date_from))
    if date_to:
        stmt = stmt.where(AuditEntry.at < _utc_start(date_to + timedelta(days=1)))
    if q.strip():
        # % and _ typed in the search box are searched for as they are, not as wildcards
        term = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{term}%"
        stmt = stmt.where(or_(AuditEntry.summary.ilike(like, escape="\\"), AuditEntry.username.ilike(like, escape="\\")))
    rows = db.execute(stmt.order_by(AuditEntry.id.desc()).limit(limit + 1)).scalars().all()
    more = len(rows) > limit
    return {
        "entries": [entry_out(e) for e in rows[:limit]],
        "more": more,
        "areas": AREAS,
    }
