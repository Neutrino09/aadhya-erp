"""Sets and "Record a set" (one bus = 1 LH + 1 RH hatrack)."""
import threading
from datetime import date

import pytest
from sqlalchemy import create_engine, text

from app import database, migrate
from conftest import add_user, log_in


def _t2_set(c):
    sets = c.get("/api/sets").json()
    return next(s for s in sets if s["code"] == "T2-SET")


def _inventory(c):
    return {r["part_no"]: r for r in c.get("/api/inventory").json()}


def _receive_everything(c, qty):
    """Stock In `qty` of every component of the T2 hatrack."""
    items = c.get("/api/items").json()
    lines = c.get(f"/api/items/{items[0]['id']}").json()["lines"]
    for line in lines:
        r = c.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": qty})
        assert r.status_code == 201, r.text
    return lines


def test_starter_data_has_the_t2_set(client):
    s = _t2_set(client)
    assert s["status"] == "Active" and not s["used"]
    assert [(line["item_code"], line["qty"]) for line in s["lines"]] == [("AS-60110", 1.0), ("AS-60111", 1.0)]


def test_check_adds_up_both_hatracks(client):
    s = _t2_set(client)
    lh = next(i for i in client.get("/api/items").json() if i["item_code"] == "AS-60110")
    per_hatrack = {line["part_no"]: line["qty"] for line in client.get(f"/api/items/{lh['id']}").json()["lines"]
                   if line["status"] == "Active"}
    r = client.post(f"/api/sets/{s['id']}/check", json={"count": 3})
    assert r.status_code == 200, r.text
    res = r.json()
    assert [(i["item_code"], i["qty"]) for i in res["items"]] == [("AS-60110", 3.0), ("AS-60111", 3.0)]
    rows = {row["part_no"]: row for row in res["rows"]}
    assert set(rows) == set(per_hatrack)
    for part_no, qty in per_hatrack.items():  # LH and RH take the same list, so a set takes twice
        assert rows[part_no]["qty_per_set"] == pytest.approx(2 * qty)
        assert rows[part_no]["required"] == pytest.approx(6 * qty)
    assert res["ok"] is False and res["short_count"] == len(rows)  # everything starts at 0


def test_record_a_set_posts_both_items_and_updates_stock(client):
    lines = _receive_everything(client, 1000)
    s = _t2_set(client)
    before = _inventory(client)

    r = client.post(f"/api/sets/{s['id']}/record", json={"count": 2, "note": "Shift 1"})
    assert r.status_code == 201, r.text
    res = r.json()
    assert [(o["number"], o["item_code"], o["qty"]) for o in res["orders"]] == [
        ("PRD-000001", "AS-60110", 2.0), ("PRD-000002", "AS-60111", 2.0)]
    assert all(o["set_code"] == "T2-SET" and o["set_count"] == 2 and o["note"] == "Shift 1" for o in res["orders"])

    after = _inventory(client)
    assert after["AS-60110"]["qty_on_hand"] == 2 and after["AS-60111"]["qty_on_hand"] == 2
    for line in lines:
        if line["status"] == "Active":
            used = before[line["part_no"]]["qty_on_hand"] - after[line["part_no"]]["qty_on_hand"]
            assert used == pytest.approx(4 * line["qty"])  # 2 sets x (LH + RH)

    history = client.get("/api/production").json()
    assert [(o["number"], o["set_code"]) for o in history] == [("PRD-000002", "T2-SET"), ("PRD-000001", "T2-SET")]
    home = client.get("/api/dashboard").json()
    assert any(m["reference"] == "PRD-000002" for m in home["recent_transactions"])
    assert _t2_set(client)["used"] is True


def test_record_is_all_or_nothing(client):
    """Enough stock for the LH hatrack but not the RH one: nothing is posted, no number is used."""
    lines = _receive_everything(client, 1000)
    s = _t2_set(client)
    screw = next(line for line in lines if line["qty"] > 1 and line["status"] == "Active")
    # leave exactly one hatrack's worth of that part
    r = client.post("/api/inventory/adjust", json={"part_id": screw["part_id"], "counted_qty": screw["qty"], "reason": "test"})
    assert r.status_code == 200, r.text
    before = _inventory(client)

    r = client.post(f"/api/sets/{s['id']}/record", json={"count": 1})
    assert r.status_code == 409
    body = r.json()
    assert body["detail"] == "Insufficient Stock"
    assert [(x["part_no"], x["required"], x["available"]) for x in body["shortages"]] == [
        (screw["part_no"], 2 * screw["qty"], screw["qty"])]
    assert _inventory(client) == before
    assert client.get("/api/production").json() == []

    client.post("/api/inventory/receipt", json={"part_id": screw["part_id"], "qty": screw["qty"]})
    r = client.post(f"/api/sets/{s['id']}/record", json={"count": 1})
    assert r.status_code == 201
    assert [o["number"] for o in r.json()["orders"]] == ["PRD-000001", "PRD-000002"]  # no gap


@pytest.mark.parametrize("count", [0, -1])
def test_record_rejects_bad_count(client, count):
    s = _t2_set(client)
    r = client.post(f"/api/sets/{s['id']}/check", json={"count": count})
    assert r.status_code == 422 and r.json()["detail"] == "Number of sets must be greater than 0"


def test_manage_sets(client):
    items = {i["item_code"]: i for i in client.get("/api/items").json()}
    lh, rh = items["AS-60110"]["id"], items["AS-60111"]["id"]

    r = client.post("/api/sets", json={"code": "t2-set", "name": "Copy", "lines": [{"item_id": lh, "qty": 1}]})
    assert r.status_code == 409 and "already used" in r.json()["detail"]  # codes are case-insensitive
    r = client.post("/api/sets", json={"code": "LH-PAIR", "name": "Two LH", "lines": [{"item_id": lh, "qty": 1}, {"item_id": lh, "qty": 1}]})
    assert r.status_code == 422 and "twice" in r.json()["detail"]
    r = client.post("/api/sets", json={"code": "LH-PAIR", "name": "Two LH", "lines": [{"item_id": lh, "qty": 0}]})
    assert r.status_code == 422
    r = client.post("/api/sets", json={"code": "LH-PAIR", "name": "Two LH", "lines": []})
    assert r.status_code == 422

    r = client.post("/api/sets", json={"code": "LH-PAIR", "name": "Two LH", "lines": [{"item_id": lh, "qty": 2}]})
    assert r.status_code == 201, r.text
    new = r.json()
    r = client.put(f"/api/sets/{new['id']}", json={"code": "PAIR", "name": "LH and two RH",
                                                    "lines": [{"item_id": lh, "qty": 1}, {"item_id": rh, "qty": 2}]})
    assert r.status_code == 200, r.text
    assert [(line["item_code"], line["qty"]) for line in r.json()["lines"]] == [("AS-60110", 1.0), ("AS-60111", 2.0)]
    check = client.post(f"/api/sets/{new['id']}/check", json={"count": 1}).json()
    assert [(i["item_code"], i["qty"]) for i in check["items"]] == [("AS-60110", 1.0), ("AS-60111", 2.0)]

    # an item in a set can't be deleted; an unused set can
    r = client.delete(f"/api/items/{rh}")
    assert r.status_code == 409 and "T2-SET" in r.json()["detail"]
    assert client.delete(f"/api/sets/{new['id']}").status_code == 204

    # an inactive set can't be recorded
    t2 = _t2_set(client)
    assert client.post(f"/api/sets/{t2['id']}/status", json={"status": "Inactive"}).status_code == 200
    r = client.post(f"/api/sets/{t2['id']}/record", json={"count": 1})
    assert r.status_code == 422 and "inactive" in r.json()["detail"]
    client.post(f"/api/sets/{t2['id']}/status", json={"status": "Active"})

    # a recorded set can't be deleted
    _receive_everything(client, 1000)
    assert client.post(f"/api/sets/{t2['id']}/record", json={"count": 1}).status_code == 201
    r = client.delete(f"/api/sets/{t2['id']}")
    assert r.status_code == 409 and "Inactive" in r.json()["detail"]


def test_concurrent_set_records_never_go_negative(client):
    """Ten people record a set at the same moment; stock covers three sets."""
    from app.services import sets
    from app.services.common import InsufficientStock

    lines = _receive_everything(client, 1000)
    limiting = next(line for line in lines if line["status"] == "Active")
    client.post("/api/inventory/adjust", json={"part_id": limiting["part_id"], "counted_qty": 6 * limiting["qty"], "reason": "test"})
    t2 = _t2_set(client)
    results = []

    def worker():
        db = database.write_session()
        try:
            sets.record(db, set_id=t2["id"], count=1, doc_date=date.today())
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
    assert results.count("ok") == 3 and results.count("short") == 7
    inv = _inventory(client)
    assert inv[limiting["part_no"]]["qty_on_hand"] == 0
    assert inv["AS-60110"]["qty_on_hand"] == 3 and inv["AS-60111"]["qty_on_hand"] == 3
    assert len(client.get("/api/production").json()) == 6


def test_upgrade_adds_the_t2_set_to_an_existing_database(empty_client):
    """A database made by version 1.1 (with the T2 items) gets the T2 set when 1.2 starts."""
    from alembic import command

    url = database.state.url
    database.state.engine.dispose()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0001")  # the tables exactly as version 1.1 made them
    engine = create_engine(url)
    now = "2026-09-29 10:00:00"
    with engine.begin() as conn:
        for pid, no in ((1, "AS-60110"), (2, "AS-60111")):
            conn.execute(text(
                "INSERT INTO parts (id, part_no, part_no_key, part_name, description, category, unit, status, extra, created_at, updated_at) "
                "VALUES (:id, :no, :no, :no, '', 'Finished Good', 'Nos', 'Active', '{}', :t, :t)"), {"id": pid, "no": no, "t": now})
            conn.execute(text("INSERT INTO items (id, part_id, status, notes, created_at, updated_at) VALUES (:id, :id, 'Active', '', :t, :t)"),
                         {"id": pid, "t": now})
        conn.execute(text("INSERT INTO production_orders (id, doc_date, item_id, part_id, qty, status, note, created_at) "
                          "VALUES (1, '2026-09-29', 1, 1, 1, 'Posted', 'made with 1.1', :t)"), {"t": now})
    engine.dispose()

    migrate.upgrade(url)
    database.configure(url)
    add_user("owner", "owner")  # the rebuilt database has no users yet
    log_in(empty_client, "owner")
    t2 = _t2_set(empty_client)
    assert [(line["item_code"], line["qty"]) for line in t2["lines"]] == [("AS-60110", 1.0), ("AS-60111", 1.0)]
    old = empty_client.get("/api/production").json()
    assert [(o["note"], o["set_code"]) for o in old] == [("made with 1.1", None)]  # earlier production is kept as it was
