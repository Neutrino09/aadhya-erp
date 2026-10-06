"""Numbers for the Home dashboard, always computed from the database."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..models import ACTIVE, Inventory, Item, Part, Sale, StockTransaction
from .common import STOCK_STATUS_LABELS, dec, f2, f4, is_critical, stock_status
from .inventory import TXN_LABELS

SEVERITY = {"out": 0, "critical": 1, "low": 2, "ok": 3}


def build(db: Session, *, money: bool) -> dict:
    """The dashboard. `money` False (Floor, Viewer): built without stock value, sales and customers, and the
    sales table is never read."""
    rows = db.execute(
        select(Part, Inventory).outerjoin(Inventory, Inventory.part_id == Part.id).where(Part.status == ACTIVE)
    ).all()

    total_value = Decimal("0")
    critical_value = Decimal("0")
    critical_count = 0
    counts = {"ok": 0, "low": 0, "critical": 0, "out": 0}
    by_category: dict[str, Decimal] = defaultdict(Decimal)
    attention = []  # low + critical
    out_of_stock = []

    for part, inv in rows:
        qty = dec(inv.qty_on_hand) if inv else Decimal("0")
        min_level = dec(inv.min_level) if inv else Decimal("0")
        critical_level = dec(inv.critical_level) if inv else Decimal("0")
        rate = dec(inv.rate) if inv else Decimal("0")
        value = qty * rate if qty > 0 else Decimal("0")
        if money:
            total_value += value
            by_category[part.category or "Uncategorised"] += value
        status = stock_status(qty, min_level, critical_level)
        counts[status] += 1
        if is_critical(qty, critical_level):
            if money:
                critical_value += value
            critical_count += 1
        entry = {
            "part_id": part.id,
            "part_no": part.part_no,
            "part_name": part.part_name,
            "category": part.category,
            "unit": part.unit,
            "qty": f4(qty),
            "min_level": f4(min_level),
            "critical_level": f4(critical_level),
            "status": status,
            "status_label": STOCK_STATUS_LABELS[status],
        }
        if money:
            entry["value"] = f2(value)
        if status in ("low", "critical"):
            attention.append(entry)
        elif status == "out":
            out_of_stock.append(entry)

    attention.sort(key=lambda e: (SEVERITY[e["status"]], e["qty"] / e["min_level"] if e["min_level"] else 0))
    out_of_stock.sort(key=lambda e: e["part_no"])

    today = date.today()

    recent_txns = db.execute(
        select(StockTransaction)
        .options(selectinload(StockTransaction.part))
        .order_by(StockTransaction.id.desc())
        .limit(10)
    ).scalars()

    item_count = db.execute(select(func.count(Item.id)).where(Item.status == ACTIVE)).scalar_one()
    last_txn = db.execute(select(func.max(StockTransaction.id))).scalar_one()

    out = {
        "as_of": today.isoformat(),
        "kpis": {
            "critical_count": critical_count,
            "total_items": len(rows),
            "item_count": item_count,
            "low_count": counts["low"] + counts["critical"],
            "out_count": counts["out"],
        },
        "status_counts": counts,
        "low_stock": attention,
        "out_of_stock": out_of_stock,
        "recent_transactions": [
            {
                "id": t.id,
                "posted_at": t.posted_at.isoformat(),
                "doc_date": t.doc_date.isoformat(),
                "part_id": t.part_id,
                "part_no": t.part.part_no,
                "part_name": t.part.part_name,
                "unit": t.part.unit,
                # stock that went out in a sale shows as a "Dispatch" without the sale number for those who don't see sales
                "type": "DISPATCH" if not money and t.txn_type == "SALE" else t.txn_type,
                "type_label": "Dispatch" if not money and t.txn_type == "SALE" else TXN_LABELS.get(t.txn_type, t.txn_type),
                "qty": f4(t.qty),
                "balance_after": f4(t.balance_after),
                "reference": "" if not money and t.txn_type == "SALE" else t.reference,
            }
            for t in recent_txns
        ],
        # Clients poll this: when it changes, they reload the dashboard.
        "version": str(last_txn or 0),
    }
    if money:
        month_start = today.replace(day=1)
        total_sales = db.execute(select(func.coalesce(func.sum(Sale.amount), 0))).scalar_one()
        month_sales = db.execute(
            select(func.coalesce(func.sum(Sale.amount), 0)).where(Sale.doc_date >= month_start)
        ).scalar_one()
        sales_count = db.execute(select(func.count(Sale.id))).scalar_one()
        recent_sales = db.execute(
            select(Sale).options(selectinload(Sale.party), selectinload(Sale.part)).order_by(Sale.id.desc()).limit(6)
        ).scalars()
        last_sale = db.execute(select(func.max(Sale.id))).scalar_one()
        out["kpis"].update({
            "inventory_value": f2(total_value),
            "critical_value": f2(critical_value),
            "total_sales": f2(total_sales),
            "month_sales": f2(month_sales),
            "sales_count": sales_count,
        })
        out["value_by_category"] = sorted(
            ({"category": k, "value": f2(v)} for k, v in by_category.items()), key=lambda e: -e["value"]
        )
        out["recent_sales"] = [
            {
                "id": s.id,
                "number": s.number,
                "doc_date": s.doc_date.isoformat(),
                "party_name": s.party.party_name,
                "part_no": s.part.part_no,
                "part_name": s.part.part_name,
                "qty": f4(s.qty),
                "amount": f2(s.amount),
            }
            for s in recent_sales
        ]
        out["version"] = f"{last_txn or 0}-{last_sale or 0}"  # a sale changes the dashboard of those who see sales
    return out
