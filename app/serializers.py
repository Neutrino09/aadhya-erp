"""Turn database rows into JSON-friendly dicts for the API.

Money and customers: a serializer that can emit them takes `money` (no default, so a caller has to decide). With
money=False the answer is BUILT without them (Floor and Viewer: permissions.sees_money). The filter in app/main.py
that strips money from their answers afterwards stays as a second layer, but nothing relies on it: tests/
test_money_flag.py switches it off and checks the answers are already clean.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from .models import Inventory, Item, ItemLine, ItemSet, Part, Party, ProductionOrder, Sale, StockTransaction
from .services.common import STOCK_STATUS_LABELS, dec, f2, f4, stock_status
from .services.inventory import TXN_LABELS
from .services.party_rules import state_name


def _ts(value) -> Optional[str]:
    return value.isoformat() if value is not None else None


def part_out(part: Part, inv: Optional[Inventory] = None, in_use: bool = False, *, money: bool) -> dict[str, Any]:
    """`money` False: without the custom columns (any of them may hold a price)."""
    inv = inv if inv is not None else part.inventory
    qty = dec(inv.qty_on_hand) if inv else Decimal("0")
    data = {
        "id": part.id,
        "part_no": part.part_no,
        "part_name": part.part_name,
        "description": part.description,
        "category": part.category,
        "unit": part.unit,
        "status": part.status,
        "source": part.source or "",
        "lead_days": part.lead_days,
        "stock": f4(qty),
        "in_use": in_use,
        "created_at": _ts(part.created_at),
        "updated_at": _ts(part.updated_at),
    }
    if money:
        data["extra"] = part.extra or {}
    return data


def party_out(party: Party, in_use: bool = False) -> dict[str, Any]:
    return {
        "id": party.id,
        "party_code": party.party_code,
        "party_name": party.party_name,
        "party_type": party.party_type,
        "contact_person": party.contact_person,
        "phone": party.phone,
        "email": party.email,
        "status": party.status,
        "extra": party.extra or {},
        "gstin": party.gstin,
        "pan": party.pan,
        "state_code": party.state_code,
        "state": state_name(party.state_code),
        "msme_category": party.msme_category,
        "udyam_no": party.udyam_no,
        "address": party.address,
        "city": party.city,
        "pincode": party.pincode,
        "payment_days": party.payment_days,
        "payment_terms": party.payment_terms,
        "bank_account_name": party.bank_account_name,
        "bank_name": party.bank_name,
        "bank_account_no": party.bank_account_no,
        "bank_ifsc": party.bank_ifsc,
        "bank_branch": party.bank_branch,
        "in_use": in_use,
        "created_at": _ts(party.created_at),
        "updated_at": _ts(party.updated_at),
    }


def line_cost(line: ItemLine) -> Decimal:
    """Cost = Qty x Rate/nos. Change it here to add scrap, overheads, etc."""
    return dec(line.qty) * dec(line.rate)


def line_out(line: ItemLine, *, money: bool) -> dict[str, Any]:
    """`money` False: without rate, cost and the custom columns."""
    data = {
        "id": line.id,
        "item_id": line.item_id,
        "sr_no": line.sr_no,
        "part_id": line.part_id,
        "part_no": line.part.part_no,
        "part_status": line.part.status,
        "component_name": line.component_name,
        "material": line.material,
        "qty": f4(line.qty),
        "unit": line.part.unit,
        "remark": line.remark,
        "status": line.status,
    }
    if money:
        data.update({"rate": f4(line.rate), "cost": f2(line_cost(line)), "extra": line.extra or {}})
    return data


def item_out(item: Item, *, money: bool, with_lines: bool = False, produced: bool = False) -> dict[str, Any]:
    """`money` False: without the total cost, and its lines without rate and cost."""
    active = [line for line in item.lines if line.status == "Active"]
    data = {
        "id": item.id,
        "part_id": item.part_id,
        "item_code": item.part.part_no,
        "item_name": item.part.part_name,
        "description": item.part.description,
        "unit": item.part.unit,
        "status": item.status,
        "notes": item.notes,
        "line_count": len(active),
        "produced": produced,
        "created_at": _ts(item.created_at),
        "updated_at": _ts(item.updated_at),
    }
    if money:
        data["total_cost"] = f2(sum((line_cost(line) for line in active), Decimal("0")))
    if with_lines:
        data["lines"] = [line_out(line, money=money) for line in item.lines]
    return data


def inventory_row(part: Part, inv: Optional[Inventory], *, money: bool) -> dict[str, Any]:
    """`money` False: quantities and levels only, without rate and value."""
    qty = dec(inv.qty_on_hand) if inv else Decimal("0")
    min_level = dec(inv.min_level) if inv else Decimal("0")
    critical_level = dec(inv.critical_level) if inv else Decimal("0")
    rate = dec(inv.rate) if inv else Decimal("0")
    status = stock_status(qty, min_level, critical_level)
    data = {
        "part_id": part.id,
        "part_no": part.part_no,
        "part_name": part.part_name,
        "category": part.category,
        "unit": part.unit,
        "part_status": part.status,
        "qty_on_hand": f4(qty),
        "min_level": f4(min_level),
        "critical_level": f4(critical_level),
        "stock_status": status,
        "stock_status_label": STOCK_STATUS_LABELS[status],
    }
    if money:
        data.update({"rate": f4(rate), "value": f2(qty * rate if qty > 0 else 0)})
    return data


def txn_out(t: StockTransaction, *, money: bool) -> dict[str, Any]:
    """`money` False: without the rate, and stock that went out in a sale shows as a "Dispatch" without the sale
    number, reference or note that would name the sale or the customer (Aadish, 3 Oct 2026)."""
    data = {
        "id": t.id,
        "posted_at": _ts(t.posted_at),
        "doc_date": t.doc_date.isoformat(),
        "part_id": t.part_id,
        "part_no": t.part.part_no,
        "part_name": t.part.part_name,
        "unit": t.part.unit,
        "type": t.txn_type,
        "type_label": TXN_LABELS.get(t.txn_type, t.txn_type),
        "qty": f4(t.qty),
        "balance_after": f4(t.balance_after),
        "reference": t.reference,
        "note": t.note,
        "ref_type": t.ref_type,
        "ref_id": t.ref_id,
    }
    if money:
        data["rate"] = None if t.rate is None else f4(t.rate)
    elif t.txn_type == "SALE" or t.ref_type == "SALE":
        data.update({"type": "DISPATCH", "type_label": "Dispatch", "reference": "", "note": "",
                     "ref_type": "DISPATCH", "ref_id": None})
    return data


def production_out(order: ProductionOrder, *, with_lines: bool = False) -> dict[str, Any]:
    data = {
        "id": order.id,
        "number": order.number,
        "doc_date": order.doc_date.isoformat(),
        "item_id": order.item_id,
        "item_code": order.part.part_no,
        "item_name": order.part.part_name,
        "unit": order.part.unit,
        "qty": f4(order.qty),
        "status": order.status,
        "note": order.note,
        "recorded_by": order.recorded_by or "",
        "component_count": len(order.lines),
        "created_at": _ts(order.created_at),
        "set_id": order.set_id,
        "set_code": order.item_set.code if order.item_set else None,
        "set_count": None if order.set_count is None else f4(order.set_count),
    }
    if with_lines:
        data["lines"] = [
            {
                "part_id": line.part_id,
                "part_no": line.part.part_no,
                "part_name": line.part.part_name,
                "unit": line.part.unit,
                "qty_per": f4(line.qty_per),
                "required": f4(line.required_qty),
                "available_before": f4(line.available_before),
                "balance_after": f4(dec(line.available_before) - dec(line.required_qty)),
            }
            for line in order.lines
        ]
    return data


def set_out(item_set: ItemSet, *, with_plan: bool, used: bool = False) -> dict[str, Any]:
    """`with_plan`: with the monthly plan. Required, so a new route has to decide (permissions.sees_plan)."""
    data = {
        "id": item_set.id,
        "code": item_set.code,
        "name": item_set.name,
        "notes": item_set.notes,
        "status": item_set.status,
        "monthly_plan": f4(item_set.monthly_plan or 0),
        "used": used,
        "lines": [
            {
                "item_id": line.item_id,
                "item_code": line.item.part.part_no,
                "item_name": line.item.part.part_name,
                "item_status": line.item.status,
                "unit": line.item.part.unit,
                "qty": f4(line.qty),
            }
            for line in item_set.lines
        ],
        "created_at": _ts(item_set.created_at),
        "updated_at": _ts(item_set.updated_at),
    }
    if not with_plan:
        del data["monthly_plan"]
    return data


def sale_out(sale: Sale) -> dict[str, Any]:
    return {
        "id": sale.id,
        "number": sale.number,
        "doc_date": sale.doc_date.isoformat(),
        "party_id": sale.party_id,
        "party_code": sale.party.party_code,
        "party_name": sale.party.party_name,
        "part_id": sale.part_id,
        "part_no": sale.part.part_no,
        "part_name": sale.part.part_name,
        "unit": sale.part.unit,
        "qty": f4(sale.qty),
        "rate": f4(sale.rate),
        "amount": f2(sale.amount),
        "reference": sale.reference,
        "note": sale.note,
        "status": sale.status,
        "created_at": _ts(sale.created_at),
    }
