"""Inventory, production, sales and the dashboard."""
import threading

import pytest


def _setup_air_vent_item(c, make_part, vent_stock=500):
    vent = make_part("AP10002", "Air Vent")
    screw = make_part("MF10003", "M4x25 Screw")
    fg = make_part("AS-60110", "Hatrack LH", category="Finished Good")
    item = c.post("/api/items", json={"part_id": fg["id"]}).json()
    c.post(f"/api/items/{item['id']}/lines", json={"part_id": vent["id"], "qty": 10, "rate": 155, "material": "PP"})
    c.post(f"/api/items/{item['id']}/lines", json={"part_id": screw["id"], "qty": 48, "rate": 1})
    if vent_stock:
        c.post("/api/inventory/receipt", json={"part_id": vent["id"], "qty": vent_stock, "rate": 155})
    return vent, screw, fg, item


def _stock(c, part_id):
    return next(r for r in c.get("/api/inventory").json() if r["part_id"] == part_id)


def test_item_lines_cost_and_status(empty_client, make_part):
    c = empty_client
    vent, screw, fg, item = _setup_air_vent_item(c, make_part, vent_stock=0)
    detail = c.get(f"/api/items/{item['id']}").json()
    assert [(line["sr_no"], line["cost"]) for line in detail["lines"]] == [(1, 1550.0), (2, 48.0)]
    assert detail["total_cost"] == 1598.0
    assert detail["lines"][0]["component_name"] == "Air Vent"  # defaults to part name

    screw_line = detail["lines"][1]
    c.post(f"/api/items/{item['id']}/lines/{screw_line['id']}/status", json={"status": "Inactive"})
    assert c.get(f"/api/items/{item['id']}").json()["total_cost"] == 1550.0

    selfref = c.post(f"/api/items/{item['id']}/lines", json={"part_id": fg["id"], "qty": 1})
    assert selfref.status_code == 422
    dup_item = c.post("/api/items", json={"part_id": fg["id"]})
    assert dup_item.status_code == 409


def test_stock_in_adjust_and_levels(empty_client, make_part):
    c = empty_client
    vent = make_part("AP10002", "Air Vent")
    r = c.post("/api/inventory/receipt", json={"part_id": vent["id"], "qty": 500, "rate": 155, "reference": "INV-1"})
    assert r.status_code == 201
    row = r.json()
    assert row["qty_on_hand"] == 500 and row["rate"] == 155 and row["value"] == 77500

    r = c.post("/api/inventory/adjust", json={"part_id": vent["id"], "counted_qty": 480, "reason": "Count"})
    assert r.json()["qty_on_hand"] == 480 and r.json()["adjusted_by"] == -20

    r = c.put(f"/api/inventory/{vent['id']}/settings", json={"min_level": 600, "critical_level": 200})
    assert r.json()["stock_status"] == "low"
    r = c.put(f"/api/inventory/{vent['id']}/settings", json={"critical_level": 480})
    assert r.json()["stock_status"] == "critical"

    txns = c.get("/api/inventory/transactions", params={"part_id": vent["id"]}).json()
    assert [(t["type"], t["qty"], t["balance_after"]) for t in txns] == [("ADJUSTMENT", -20, 480), ("RECEIPT", 500, 500)]

    no_reason = c.post("/api/inventory/adjust", json={"part_id": vent["id"], "counted_qty": 1, "reason": ""})
    assert no_reason.status_code == 422


def test_production_blocks_on_insufficient_stock(empty_client, make_part):
    c = empty_client
    vent, screw, fg, item = _setup_air_vent_item(c, make_part, vent_stock=500)

    check = c.post("/api/production/check", json={"item_id": item["id"], "qty": 10}).json()
    assert check["ok"] is False and check["short_count"] == 1
    rows = {r["part_no"]: r for r in check["rows"]}
    assert rows["AP10002"]["required"] == 100 and rows["AP10002"]["balance_after"] == 400
    assert rows["MF10003"]["required"] == 480 and rows["MF10003"]["ok"] is False

    r = c.post("/api/production", json={"item_id": item["id"], "qty": 10})
    assert r.status_code == 409
    assert r.json()["detail"] == "Insufficient Stock"
    assert r.json()["shortages"][0]["part_no"] == "MF10003"
    assert _stock(c, vent["id"])["qty_on_hand"] == 500  # nothing posted
    assert c.get("/api/production").json() == []

    # a refused run doesn't use up a number (matters on PostgreSQL, where ids aren't rolled back)
    c.post("/api/inventory/receipt", json={"part_id": screw["id"], "qty": 480})
    ok = c.post("/api/production", json={"item_id": item["id"], "qty": 10})
    assert ok.status_code == 201 and ok.json()["number"] == "PRD-000001"


def test_production_consumes_components_and_adds_finished_goods(empty_client, make_part):
    c = empty_client
    vent, screw, fg, item = _setup_air_vent_item(c, make_part, vent_stock=500)
    c.post("/api/inventory/receipt", json={"part_id": screw["id"], "qty": 1000, "rate": 1})

    r = c.post("/api/production", json={"item_id": item["id"], "qty": 10, "note": "Shift 1"})
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["number"] == "PRD-000001" and order["component_count"] == 2
    assert _stock(c, vent["id"])["qty_on_hand"] == 400  # 500 - 10 x 10
    assert _stock(c, screw["id"])["qty_on_hand"] == 520
    assert _stock(c, fg["id"])["qty_on_hand"] == 10

    lines = {line["part_no"]: line for line in c.get(f"/api/production/{order['id']}").json()["lines"]}
    assert lines["AP10002"]["available_before"] == 500 and lines["AP10002"]["balance_after"] == 400

    # items with production can't be deleted
    assert c.delete(f"/api/items/{item['id']}").status_code == 409


def test_sale_reduces_finished_stock_and_feeds_dashboard(empty_client, make_part):
    c = empty_client
    vent, screw, fg, item = _setup_air_vent_item(c, make_part, vent_stock=500)
    c.post("/api/inventory/receipt", json={"part_id": screw["id"], "qty": 1000, "rate": 1})
    c.post("/api/production", json={"item_id": item["id"], "qty": 5})
    party = c.post("/api/parties", json={"party_code": "FML", "party_name": "Force Motors", "party_type": "Customer"}).json()

    too_many = c.post("/api/sales", json={"party_id": party["id"], "part_id": fg["id"], "qty": 6, "rate": 25381.53})
    assert too_many.status_code == 409 and too_many.json()["detail"] == "Insufficient Stock"

    r = c.post("/api/sales", json={"party_id": party["id"], "part_id": fg["id"], "qty": 2, "rate": 25381.53,
                                   "reference": "INV/26-27/001"})
    assert r.status_code == 201
    sale = r.json()
    assert sale["number"] == "SAL-000001" and sale["amount"] == 50763.06
    assert _stock(c, fg["id"])["qty_on_hand"] == 3

    dash = c.get("/api/dashboard").json()
    assert dash["kpis"]["total_sales"] == 50763.06 and dash["kpis"]["sales_count"] == 1
    assert dash["recent_sales"][0]["number"] == "SAL-000001"
    assert dash["recent_transactions"][0]["type"] == "SALE"

    # a party with sales can't be deleted
    assert c.delete(f"/api/parties/{party['id']}").status_code == 409


def test_dashboard_values(empty_client, make_part):
    c = empty_client
    a = make_part("A1", category="Hardware")
    b = make_part("B1", category="Plywood")
    make_part("C1", category="Hardware")  # never received: out of stock
    c.post("/api/inventory/receipt", json={"part_id": a["id"], "qty": 100, "rate": 2.5})
    c.post("/api/inventory/receipt", json={"part_id": b["id"], "qty": 10, "rate": 35})
    c.put(f"/api/inventory/{b['id']}/settings", json={"min_level": 20, "critical_level": 10})
    c.put(f"/api/inventory/{a['id']}/settings", json={"min_level": 150})

    d = c.get("/api/dashboard").json()
    k = d["kpis"]
    assert k["inventory_value"] == 600.0  # 100 x 2.5 + 10 x 35
    assert k["critical_value"] == 350.0 and k["critical_count"] == 1
    assert k["total_items"] == 3 and k["out_count"] == 1 and k["low_count"] == 2
    assert d["status_counts"] == {"ok": 0, "low": 1, "critical": 1, "out": 1}
    assert [e["status"] for e in d["low_stock"]] == ["critical", "low"]
    assert {e["category"]: e["value"] for e in d["value_by_category"]} == {"Plywood": 350.0, "Hardware": 250.0}


def test_concurrent_production_never_goes_negative(empty_client, make_part):
    """Ten simultaneous production posts; stock only covers four of them."""
    from app import database
    from app.services import production
    from app.services.common import InsufficientStock

    c = empty_client
    vent, screw, fg, item = _setup_air_vent_item(c, make_part, vent_stock=40)
    c.post("/api/inventory/receipt", json={"part_id": screw["id"], "qty": 100000, "rate": 1})

    results = []

    def worker():
        db = database.write_session()
        try:
            production.post_production(db, item_id=item["id"], qty=1, doc_date=__import__("datetime").date.today())
            db.commit()
            results.append("ok")
        except InsufficientStock:
            db.rollback()
            results.append("short")
        finally:
            db.close()

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert results.count("ok") == 4 and results.count("short") == 6
    assert _stock(c, vent["id"])["qty_on_hand"] == 0
    assert _stock(c, fg["id"])["qty_on_hand"] == 4


@pytest.mark.parametrize("qty", [0, -5])
def test_production_rejects_bad_quantity(client, qty):
    item = client.get("/api/items").json()[0]
    r = client.post("/api/production/check", json={"item_id": item["id"], "qty": qty})
    assert r.status_code == 422
    assert r.json()["detail"] == "Qty must be greater than 0"
