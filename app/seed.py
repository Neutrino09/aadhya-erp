"""Load the T2 hatrack starter data into an empty database.

    python -m app.seed          # loads it only if there are no parts yet
"""
from __future__ import annotations

import sys
from decimal import Decimal

from sqlalchemy import func, select

from . import database
from .models import Item, ItemLine, Part
from .seed_data.t2_hatrack import COMPONENTS, FINISHED_GOODS
from .services import masters, sets
from .services.common import q4


def seed_t2(db) -> str:
    parts: dict[str, Part] = {}
    for sr, part_no, name, category, material, qty, unit, rate, remark in COMPONENTS:
        description = remark if part_no.startswith("TMP-") else ""
        part = masters.create_part(db, part_no=part_no, part_name=name, unit=unit, category=category,
                                   description=description)
        part.inventory.rate = q4(rate)
        parts[part_no] = part

    items: list[Item] = []
    material_cost = sum((Decimal(str(c[5])) * Decimal(str(c[7])) for c in COMPONENTS), Decimal("0"))
    for part_no, name, description in FINISHED_GOODS:
        fg = masters.create_part(db, part_no=part_no, part_name=name, unit="Nos", category="Finished Good",
                                 description=description)
        fg.inventory.rate = q4(material_cost)  # valued at material cost until a costing method is chosen
        item = Item(part_id=fg.id, notes="Loaded from T2 Child Part BOM (27-Sep-2026). Same component list for LH and RH.")
        db.add(item)
        db.flush()
        items.append(item)
        for sr, comp_no, comp_name, _category, material, qty, _unit, rate, remark in COMPONENTS:
            db.add(
                ItemLine(
                    item_id=item.id,
                    sr_no=sr,
                    part_id=parts[comp_no].id,
                    component_name=comp_name,
                    material=material,
                    qty=q4(qty),
                    rate=q4(rate),
                    remark=remark,
                )
            )
    db.flush()
    # One bus takes one LH and one RH hatrack: "Record a set" posts both.
    sets.create(db, code="T2-SET", name="T2 hatrack set (LH + RH)", notes="One bus takes one LH and one RH hatrack.",
                lines=[{"item_id": item.id, "qty": 1} for item in items])
    return f"{len(COMPONENTS)} components, {len(FINISHED_GOODS)} items (AS-60110, AS-60111), set T2-SET"


def seed_if_empty() -> str | None:
    db = database.write_session()
    try:
        if db.execute(select(func.count(Part.id))).scalar():
            return None
        summary = seed_t2(db)
        from . import audit

        audit.write(db, action="system.seed", user_id=None, username=audit.SERVER,
                    summary=f"On the server: loaded the T2 starter data ({summary})", details={"loaded": str(summary)})
        db.commit()
        return summary
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":  # pragma: no cover
    from . import migrate
    from .config import settings

    url = settings.require_database_url()
    database.configure(url)
    migrate.upgrade(url)
    result = seed_if_empty()
    print(f"Loaded {result}" if result else "Database already has parts; nothing loaded.")
    sys.exit(0)
