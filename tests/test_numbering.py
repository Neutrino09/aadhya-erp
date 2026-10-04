"""Gap-free document numbers (PRD, SAL): migration 0006 and app/services/numbering.py."""
import threading

import pytest
from sqlalchemy import create_engine, text

from app import database, migrate
from app.services import numbering

from conftest import TEST_DATABASE_URL, log_in


def _stock_up(c, item_id, sets):
    for line in c.get(f"/api/items/{item_id}").json()["lines"]:
        c.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * sets})


def test_numbers_continue_without_gaps_after_refusals(client):
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 50}).status_code == 409  # Insufficient Stock
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000002"


def test_a_failed_save_gives_its_number_back(client, monkeypatch):
    """Anything that goes wrong after the number was taken (here: writing the stock movements) undoes it."""
    from app.services import production

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    original = production.post_movements

    def broken(*a, **kw):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(production, "post_movements", broken)
    with pytest.raises(RuntimeError):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    monkeypatch.setattr(production, "post_movements", original)
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"


def test_numbers_show_on_the_document_and_its_stock_movements(client):
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 1)
    order = client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()
    moves = client.get("/api/inventory/transactions?limit=500").json()
    assert {m["reference"] for m in moves if m["ref_type"] == "PRODUCTION"} == {order["number"]}


def test_an_upgraded_database_keeps_its_numbers_and_carries_on(empty_client):
    """Documents made before migration 0006 keep the number they showed (their id); new ones follow on."""
    from alembic import command

    url = database.state.url
    database.state.engine.dispose()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0005")
    engine = create_engine(url)
    now = "2026-10-03 10:00:00"
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO parts (id, part_no, part_no_key, part_name, description, category, unit, status, extra, created_at, updated_at) "
                          "VALUES (1, 'FG-1', 'FG-1', 'Finished', '', 'Finished Good', 'Nos', 'Active', '{}', :t, :t)"), {"t": now})
        conn.execute(text("INSERT INTO items (id, part_id, status, notes, created_at, updated_at) VALUES (1, 1, 'Active', '', :t, :t)"), {"t": now})
        for order_id in (3, 7):  # an older gap stays as it was
            conn.execute(text("INSERT INTO production_orders (id, doc_date, item_id, part_id, qty, status, note, created_at) "
                              "VALUES (:i, '2026-10-03', 1, 1, 1, 'Posted', '', :t)"), {"i": order_id, "t": now})
    engine.dispose()
    migrate.upgrade(url)
    database.configure(url)
    log_in(empty_client, "owner")  # users survive the step back to 0005
    assert sorted(o["number"] for o in empty_client.get("/api/production").json()) == ["PRD-000003", "PRD-000007"]
    db = database.write_session()
    try:
        assert numbering.next_number(db, numbering.PRODUCTION) == 8 and numbering.next_number(db, numbering.SALE) == 1
        db.rollback()
    finally:
        db.close()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="row locks: PostgreSQL only")
def test_sales_saved_at_the_same_moment_get_consecutive_numbers(client):
    from fastapi.testclient import TestClient

    from app.main import app

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 6)
    for _ in range(6):
        assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).status_code == 201
    party = client.post("/api/parties", json={"party_code": "FML", "party_name": "Force Motors", "party_type": "Customer"}).json()
    cookies = client.cookies
    numbers, errors = [], []

    def sell():
        c = TestClient(app, headers=client.headers, cookies=cookies)
        r = c.post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 1, "rate": 100})
        (numbers if r.status_code == 201 else errors).append(r.json().get("number") or r.text)

    threads = [threading.Thread(target=sell) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    # 6 hatracks in stock: 6 sales go through with SAL-000001..6, the other 2 are refused without a number
    assert sorted(numbers) == [f"SAL-{n:06d}" for n in range(1, 7)], (numbers, errors)
    assert len(errors) == 2 and all("Insufficient Stock" in e for e in errors)
