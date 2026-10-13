"""Suggested low and critical stock levels, from the monthly plan and each part's delivery time.

Decided with Aadish on 6 Oct 2026 (docs/DECISIONS.md):
* Daily use of a part = (sets planned a month x the part's quantity in one set) / 30, added up over
  every active set with a plan. A month is taken as 30 days because delivery times are calendar days.
* Critical = daily use x delivery days: below this, stock runs out before a new order can arrive.
* Low ("order now") = daily use x (delivery days + safety days). Safety days start at 7; the owner
  changes them on the Suggested levels screen.
* Suggestions are rounded up to a whole number (never less stock than needed). Daily use is kept as an
  exact fraction (e.g. 50/3), so an exact whole number such as 500 is never rounded up to 501.
* The app only suggests. The owner applies them (one part or all), so a level set by hand never
  changes without the owner.
* An item that can't be produced (inactive in Bill of Material, or its part inactive) uses nothing,
  even inside a planned set: recording that set is refused anyway (production.check_producible).
"""
from __future__ import annotations

import math
from collections import OrderedDict
from decimal import Decimal
from fractions import Fraction

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..models import ACTIVE, AppSetting, Inventory, Item, ItemLine, ItemSet, ItemSetLine, Part
from .common import Invalid, dec, f4
from .production import component_totals

# Where a part comes from. The codes in Aadish's sheet ("T2 hatrck Child Part ,BOM+.xlsx") map onto these.
SOURCES = ["Ace", "Indore", "Madhya Pradesh", "Bangalore", "Outside"]
SOURCE_CODES = {"ACE": "Ace", "IN": "Indore", "OV-MP": "Madhya Pradesh", "OV-BLR": "Bangalore", "OV": "Outside"}

DAYS_PER_MONTH = 30
SAFETY_DAYS_KEY = "reorder_safety_days"
DEFAULT_SAFETY_DAYS = 7
MAX_SAFETY_DAYS = 365
MAX_LEAD_DAYS = 365


def clean_source(value) -> str:
    """'' or one of SOURCES. Accepts the sheet's codes (OV-MP) and any capitalisation ('indore')."""
    text = str(value or "").strip()
    if not text:
        return ""
    by_name = {s.lower(): s for s in SOURCES}
    found = by_name.get(text.lower()) or SOURCE_CODES.get(text.upper())
    if found is None:
        raise Invalid(f"Source must be one of {', '.join(SOURCES)} (got '{text}')")
    return found


def clean_lead_days(value) -> int | None:
    """None (not set) or whole days from 0 to MAX_LEAD_DAYS."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        days = Decimal(str(value).strip())
        finite = days.is_finite()  # NaN, sNaN and Infinity are not days
    except Exception:  # noqa: BLE001 - any parse error is the same mistake
        finite = False
    if not finite:
        raise Invalid(f"Delivery days must be a whole number of days (got '{value}')")
    if days != days.to_integral_value() or days < 0 or days > MAX_LEAD_DAYS:
        raise Invalid(f"Delivery days must be a whole number from 0 to {MAX_LEAD_DAYS} (got '{value}')")
    return int(days)


def safety_days(db: Session, *, lock: bool = False) -> int:
    """`lock`: read it with a row lock (PostgreSQL), before changing it, so two saves at once queue up."""
    row = db.get(AppSetting, SAFETY_DAYS_KEY, with_for_update=lock or None, populate_existing=lock)
    try:
        return int(row.value) if row is not None else DEFAULT_SAFETY_DAYS
    except ValueError:
        return DEFAULT_SAFETY_DAYS


def set_safety_days(db: Session, days: int) -> int:
    if days < 0 or days > MAX_SAFETY_DAYS:
        raise Invalid(f"Safety days must be from 0 to {MAX_SAFETY_DAYS}")
    row = db.get(AppSetting, SAFETY_DAYS_KEY)
    if row is None:
        db.add(AppSetting(key=SAFETY_DAYS_KEY, value=str(days)))
    else:
        row.value = str(days)
    db.flush()
    return days


def daily_use(db: Session) -> tuple[dict[int, Fraction], list[ItemSet]]:
    """Each part's use per day (exact) from the active sets that have a monthly plan, and those sets."""
    planned = list(
        db.execute(
            select(ItemSet)
            .where(ItemSet.status == ACTIVE, ItemSet.monthly_plan > 0)
            .options(
                selectinload(ItemSet.lines).selectinload(ItemSetLine.item).selectinload(Item.part),
                selectinload(ItemSet.lines).selectinload(ItemSetLine.item).selectinload(Item.lines)
                .selectinload(ItemLine.part),
            )
            .order_by(ItemSet.code_key)
        ).scalars()
    )
    use: dict[int, Fraction] = {}
    for item_set in planned:
        per_set: "OrderedDict[int, dict]" = OrderedDict()
        for line in item_set.lines:
            item = line.item
            if item.status != ACTIVE or item.part.status != ACTIVE:
                continue  # can't be produced, so it uses nothing (production.check_producible)
            if not any(l.status == ACTIVE for l in item.lines):
                continue  # an item without active components uses nothing
            component_totals(item, line.qty, into=per_set)
        for part_id, entry in per_set.items():
            per_day = Fraction(entry["qty_per"]) * Fraction(dec(item_set.monthly_plan)) / DAYS_PER_MONTH
            use[part_id] = use.get(part_id, Fraction(0)) + per_day
    return use, planned


def suggestion(per_day: Fraction, lead_days: int | None, margin: int) -> tuple[Decimal, Decimal] | None:
    """(low, critical), each rounded up to a whole number, or None when there is nothing to base it on."""
    if lead_days is None or per_day <= 0:
        return None
    return Decimal(math.ceil(per_day * (lead_days + margin))), Decimal(math.ceil(per_day * lead_days))


def compute(db: Session) -> dict:
    """Every active part that a planned set uses, with its current and suggested levels, all exact
    (Decimal and Fraction). Applying uses these; suggestions() turns them into the screen's answer."""
    margin = safety_days(db)
    use, planned = daily_use(db)
    rows = []
    if use:
        parts = db.execute(
            select(Part, Inventory)
            .outerjoin(Inventory, Inventory.part_id == Part.id)
            .where(Part.id.in_(list(use)), Part.status == ACTIVE)
            .order_by(Part.part_no_key)
        ).all()
        for part, inv in parts:
            current_low = dec(inv.min_level) if inv else Decimal("0")
            current_critical = dec(inv.critical_level) if inv else Decimal("0")
            sug = suggestion(use[part.id], part.lead_days, margin)
            rows.append({
                "part": part,
                "per_day": use[part.id],
                "min_level": current_low,
                "critical_level": current_critical,
                "suggested": sug,  # (low, critical) or None
                "differs": sug is not None and (sug[0] != current_low or sug[1] != current_critical),
            })
    return {"safety_days": margin, "sets": planned, "rows": rows}


def suggestions(db: Session) -> dict:
    """compute() as the screen's answer (numbers as JSON floats, like every other answer)."""
    result = compute(db)
    return {
        "safety_days": result["safety_days"],
        "days_per_month": DAYS_PER_MONTH,
        "sets": [{"id": s.id, "code": s.code, "name": s.name, "monthly_plan": f4(s.monthly_plan)}
                 for s in result["sets"]],
        "rows": [
            {
                "part_id": r["part"].id,
                "part_no": r["part"].part_no,
                "part_name": r["part"].part_name,
                "unit": r["part"].unit,
                "source": r["part"].source,
                "lead_days": r["part"].lead_days,
                "per_day": f4(Decimal(r["per_day"].numerator) / Decimal(r["per_day"].denominator)),
                "min_level": f4(r["min_level"]),
                "critical_level": f4(r["critical_level"]),
                "suggested_min_level": None if r["suggested"] is None else f4(r["suggested"][0]),
                "suggested_critical_level": None if r["suggested"] is None else f4(r["suggested"][1]),
                "differs": r["differs"],
            }
            for r in result["rows"]
        ],
    }
