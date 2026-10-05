"""Suggested low and critical levels (services/reorder.py). The owner's alone, like the levels themselves."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..permissions import LEVELS
from ..schemas import ReorderApplyIn, ReorderSettingsIn
from ..services import inventory as stock
from ..services import reorder
from ..services.common import Invalid

router = APIRouter(prefix="/api/reorder", tags=["Suggested levels"])


@router.get("", dependencies=[Depends(LEVELS)])
def get_suggestions(db: Session = Depends(get_db)):
    return reorder.suggestions(db)


@router.put("/settings", dependencies=[Depends(LEVELS)])
def save_settings(body: ReorderSettingsIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    old = reorder.safety_days(db)
    new = reorder.set_safety_days(db, body.safety_days)
    if new != old:
        audit.log(db, "settings.reorder", f"Safety days for suggested levels: {old} -> {new}",
                  details={"safety_days": [old, new]})
    db.commit()
    return reorder.suggestions(db)


@router.post("/apply", dependencies=[Depends(LEVELS)])
def apply(body: ReorderApplyIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    """Use the suggested levels for these parts. They are worked out again here, never taken from the screen."""
    wanted = sorted(set(body.part_ids))

    def current() -> dict[int, dict]:
        rows = {r["part_id"]: r for r in reorder.suggestions(db)["rows"]}
        missing = [pid for pid in wanted if rows.get(pid, {}).get("suggested_min_level") is None]
        if missing:
            raise Invalid(f"{len(missing)} of these parts have no suggestion (no delivery days, not in a planned set, "
                          "inactive or not found). Reload the list and try again.")
        return rows

    current()  # parts that don't exist or have no suggestion are refused before anything is locked or written
    stock.lock_inventory(db, wanted)  # one at a time with anyone else changing these levels
    rows = current()  # again, with the levels as they are now that the rows are locked
    changed = []
    for pid in sorted(wanted, key=lambda p: rows[p]["part_no"]):
        r = rows[pid]
        if not r["differs"]:
            continue
        stock.set_levels(db, part_id=pid, min_level=r["suggested_min_level"], critical_level=r["suggested_critical_level"])
        changed.append({"part_no": r["part_no"],
                        "min_level": [trail.qty(r["min_level"]), trail.qty(r["suggested_min_level"])],
                        "critical_level": [trail.qty(r["critical_level"]), trail.qty(r["suggested_critical_level"])]})
    if changed:
        names = ", ".join(c["part_no"] for c in changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
        audit.log(db, "stock.levels_suggested",
                  f"Used the suggested low and critical levels for {len(changed)} part{'s' if len(changed) != 1 else ''}: {names}",
                  details={"safety_days": reorder.safety_days(db), "parts": changed})
    db.commit()
    return {**reorder.suggestions(db), "applied": len(changed)}
