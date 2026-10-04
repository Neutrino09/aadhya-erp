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


# ---------- tester additions (gap-free numbers, commit 35c1ccd) ----------

from datetime import date  # noqa: E402

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.models import DocCounter, ProductionOrder, Sale  # noqa: E402
from conftest import add_user, client_as  # noqa: E402

ON_POSTGRES = bool(TEST_DATABASE_URL)


def _t2(c):
    return next(s for s in c.get("/api/sets").json() if s["code"] == "T2-SET")


def _fill_for_sets(c, count):
    for item in c.get("/api/items").json():
        _stock_up(c, item["id"], count)


def _party(c, code="FML"):
    r = c.post("/api/parties", json={"party_code": code, "party_name": f"Party {code}", "party_type": "Customer"})
    assert r.status_code == 201, r.text
    return r.json()


def _numbers(c, url):
    return sorted(d["number"] for d in c.get(url).json())


def _counters_and_max():
    """(counter PRD, max PRD doc_no, count PRD, counter SAL, max SAL doc_no, count SAL), read straight from the database."""
    db = database.write_session()
    try:
        out = []
        for name, model in (("PRD", ProductionOrder), ("SAL", Sale)):
            out.append(db.execute(select(DocCounter.last_value).where(DocCounter.name == name)).scalar_one())
            out.append(db.execute(select(func.coalesce(func.max(model.doc_no), 0))).scalar_one())
            out.append(db.execute(select(func.count(model.id))).scalar_one())
        return tuple(out)
    finally:
        db.close()


def _assert_in_step():
    """The counter equals the highest number used and the count of documents: no gap, never behind."""
    prd, prd_max, prd_n, sal, sal_max, sal_n = _counters_and_max()
    assert prd == prd_max == prd_n, ("PRD", prd, prd_max, prd_n)
    assert sal == sal_max == sal_n, ("SAL", sal, sal_max, sal_n)


def _sell_one(c, party, part_id, rate=100):
    return c.post("/api/sales", json={"party_id": party["id"], "part_id": part_id, "qty": 1, "rate": rate})


def test_a_set_of_two_items_takes_two_consecutive_numbers_and_a_refused_set_takes_none(client):
    t2 = _t2(client)
    item = client.get("/api/items").json()[0]
    _fill_for_sets(client, 1)
    _stock_up(client, item["id"], 1)  # one extra of the first hatrack
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"

    r = client.post(f"/api/sets/{t2['id']}/record", json={"count": 5})
    assert r.status_code == 409 and "Insufficient Stock" in r.text

    r = client.post(f"/api/sets/{t2['id']}/record", json={"count": 1})
    assert r.status_code in (200, 201), r.text
    assert [o["number"] for o in r.json()["orders"]] == ["PRD-000002", "PRD-000003"]

    r = client.post(f"/api/sets/{t2['id']}/record", json={"count": 1})  # stock used up
    assert r.status_code == 409 and "Insufficient Stock" in r.text
    _stock_up(client, item["id"], 1)
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000004"
    assert _numbers(client, "/api/production") == [f"PRD-{n:06d}" for n in range(1, 5)]
    _assert_in_step()


def test_invalid_requests_take_no_number(client):
    """Refusals other than stock (bad quantity, inactive party, unknown part) also leave no gap."""
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 3)
    party = _party(client)
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 0}).status_code in (400, 422)
    assert client.post("/api/production", json={"item_id": 999999, "qty": 1}).status_code == 404
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"
    client.post("/api/production", json={"item_id": item["id"], "qty": 1})

    assert client.post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 1, "rate": -1}).status_code in (400, 422)
    assert client.post("/api/sales", json={"party_id": 999999, "part_id": item["part_id"], "qty": 1, "rate": 1}).status_code == 404
    assert client.post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 5, "rate": 1}).status_code == 409
    assert _sell_one(client, party, item["part_id"]).json()["number"] == "SAL-000001"
    _assert_in_step()


def test_production_and_sale_numbers_are_independent(client):
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 3)
    party = _party(client)
    seen = []
    for _ in range(3):
        seen.append(client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"])
        seen.append(_sell_one(client, party, item["part_id"]).json()["number"])
    assert seen == ["PRD-000001", "SAL-000001", "PRD-000002", "SAL-000002", "PRD-000003", "SAL-000003"]
    _assert_in_step()


def test_a_failed_sale_gives_its_number_back(client, monkeypatch):
    from app.services import sales

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    client.post("/api/production", json={"item_id": item["id"], "qty": 2})
    party = _party(client)
    assert _sell_one(client, party, item["part_id"]).json()["number"] == "SAL-000001"
    original = sales.post_movements

    def broken(*a, **kw):
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(sales, "post_movements", broken)
    with pytest.raises(RuntimeError):
        _sell_one(client, party, item["part_id"])
    monkeypatch.setattr(sales, "post_movements", original)
    assert _sell_one(client, party, item["part_id"]).json()["number"] == "SAL-000002"
    _assert_in_step()


def test_a_set_that_fails_on_its_second_item_gives_both_numbers_back(client, monkeypatch):
    """The first item of the set already took PRD-000001 and posted its stock; the second fails: all undone."""
    from app.services import production

    t2 = _t2(client)
    _fill_for_sets(client, 1)
    stock_before = {r["part_id"]: r["qty_on_hand"] for r in client.get("/api/inventory?include_inactive=true").json()}
    ledger_before = len(client.get("/api/inventory/transactions?limit=1000").json())
    original = production.post_movements
    calls = {"n": 0}

    def fail_second(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("failure on the second item")
        return original(*a, **kw)

    monkeypatch.setattr(production, "post_movements", fail_second)
    with pytest.raises(RuntimeError):
        client.post(f"/api/sets/{t2['id']}/record", json={"count": 1})
    monkeypatch.setattr(production, "post_movements", original)
    assert calls["n"] == 2
    assert client.get("/api/production").json() == []
    assert {r["part_id"]: r["qty_on_hand"] for r in client.get("/api/inventory?include_inactive=true").json()} == stock_before
    assert len(client.get("/api/inventory/transactions?limit=1000").json()) == ledger_before
    r = client.post(f"/api/sets/{t2['id']}/record", json={"count": 1})
    assert [o["number"] for o in r.json()["orders"]] == ["PRD-000001", "PRD-000002"]
    _assert_in_step()


def test_a_failure_at_commit_gives_the_number_back(client, monkeypatch):
    """The last possible moment: the commit itself fails (e.g. the connection drops)."""
    from sqlalchemy.orm import Session

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    original = Session.commit
    state = {"armed": True}

    def failing_commit(self):
        if state["armed"] and any(isinstance(o, ProductionOrder) for o in self.identity_map.values()):
            state["armed"] = False
            raise RuntimeError("connection lost at commit")
        return original(self)

    monkeypatch.setattr(Session, "commit", failing_commit)
    with pytest.raises(RuntimeError, match="connection lost"):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    monkeypatch.setattr(Session, "commit", original)
    assert client.get("/api/production").json() == []
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"
    _assert_in_step()


def test_numbers_show_on_every_screen_that_lists_them(client):
    """Production list and detail, sales list and detail, dashboard recent sales, stock ledger and audit trail."""
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    party = _party(client)
    o1 = client.post("/api/production", json={"item_id": item["id"], "qty": 2}).json()
    s1 = _sell_one(client, party, item["part_id"]).json()
    s2 = _sell_one(client, party, item["part_id"]).json()
    assert (o1["number"], s1["number"], s2["number"]) == ("PRD-000001", "SAL-000001", "SAL-000002")

    assert client.get(f"/api/production/{o1['id']}").json()["number"] == "PRD-000001"
    assert client.get(f"/api/sales/{s2['id']}").json()["number"] == "SAL-000002"
    assert [s["number"] for s in client.get("/api/sales").json()] == ["SAL-000002", "SAL-000001"]
    assert [s["number"] for s in client.get("/api/dashboard").json()["recent_sales"]] == ["SAL-000002", "SAL-000001"]
    refs = {(m["ref_type"], m["reference"]) for m in client.get("/api/inventory/transactions?limit=500").json() if m["ref_type"]}
    assert {("PRODUCTION", "PRD-000001"), ("SALE", "SAL-000001"), ("SALE", "SAL-000002")} <= refs


def test_numbers_follow_doc_no_not_the_row_id(client):
    """After a failed save on PostgreSQL the id sequence moves on; the number shown must not."""
    from app.services import sales

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 2)
    client.post("/api/production", json={"item_id": item["id"], "qty": 2})
    party = _party(client)
    original = sales.post_movements
    sales.post_movements = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        with pytest.raises(RuntimeError):
            _sell_one(client, party, item["part_id"])
    finally:
        sales.post_movements = original
    sale = _sell_one(client, party, item["part_id"]).json()
    assert sale["number"] == "SAL-000001"
    if ON_POSTGRES:
        assert sale["id"] == 2  # the id has a gap, the number does not


def test_the_database_refuses_a_duplicate_number(client):
    """doc_no is unique: if the counter were ever behind, the save would fail rather than repeat a number."""
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 1)
    client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    db = database.write_session()
    try:
        first = db.execute(select(ProductionOrder)).scalar_one()
        db.add(ProductionOrder(doc_no=first.doc_no, doc_date=first.doc_date, item_id=first.item_id,
                               part_id=first.part_id, qty=1, note=""))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        db.close()


def test_a_missing_counter_stops_the_save_with_a_clear_message_and_changes_nothing(client):
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 1)
    stock_before = client.get("/api/inventory?include_inactive=true").json()
    db = database.write_session()
    try:
        db.execute(text("DELETE FROM doc_counters WHERE name = 'PRD'"))
        db.commit()
    finally:
        db.close()
    with pytest.raises(RuntimeError, match="run the database upgrade"):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    assert client.get("/api/production").json() == []
    assert client.get("/api/inventory?include_inactive=true").json() == stock_before


def test_a_session_used_after_a_commit_still_gets_the_latest_number(client):
    """Sessions are made with expire_on_commit=False. A script or future batch job that keeps one session
    across commits must not reuse a stale counter value that another session has since raised."""
    db_a, db_b = database.write_session(), database.write_session()
    try:
        assert numbering.next_number(db_a, numbering.SALE) == 1
        db_a.commit()
        assert numbering.next_number(db_b, numbering.SALE) == 2
        db_b.commit()
        assert numbering.next_number(db_a, numbering.SALE) == 3  # stale identity map would give 2 again
        db_a.commit()
    finally:
        db_a.close()
        db_b.close()


@pytest.mark.skipif(not ON_POSTGRES, reason="row locks: PostgreSQL only")
def test_production_and_sets_recorded_at_the_same_moment_get_unique_gap_free_numbers(client):
    """12 single productions and 8 sets (2 numbers each) race; stock runs out part way. Every number is used
    once, there are no gaps, stock never goes negative."""
    import random

    from app.services import production, sets
    from app.services.common import InsufficientStock

    items = client.get("/api/items").json()
    t2 = _t2(client)
    _fill_for_sets(client, 10)  # enough for 10 of each hatrack: 20 pieces, asked for 12 + 16 = 28
    results, errors = [], []
    barrier = threading.Barrier(20)

    def worker(kind, item_id):
        db = database.write_session()
        try:
            barrier.wait()
            if kind == "set":
                _, orders = sets.record(db, set_id=t2["id"], count=1, doc_date=date.today())
                nums = [o.doc_no for o in orders]
            else:
                nums = [production.post_production(db, item_id=item_id, qty=1, doc_date=date.today()).doc_no]
            db.commit()
            results.append((kind, nums))
        except InsufficientStock:
            db.rollback()
            results.append((kind, None))
        except Exception as exc:  # noqa: BLE001 - a deadlock or unique violation is a failure
            db.rollback()
            errors.append(repr(exc))
        finally:
            db.close()

    jobs = [("set", None)] * 8 + [("one", items[i % 2]["id"]) for i in range(12)]
    random.Random(7).shuffle(jobs)
    threads = [threading.Thread(target=worker, args=job) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    used = [n for _, nums in results if nums for n in nums]
    assert len(used) == len(set(used)) and sorted(used) == list(range(1, len(used) + 1))
    for kind, nums in results:  # a set's two orders are consecutive
        if kind == "set" and nums:
            assert sorted(nums) == list(range(min(nums), min(nums) + 2))
    assert len(used) == 20  # all 20 finished pieces' worth of parts got used
    assert all(r["qty_on_hand"] >= 0 for r in client.get("/api/inventory?include_inactive=true").json())
    _assert_in_step()


@pytest.mark.skipif(not ON_POSTGRES, reason="row locks: PostgreSQL only")
def test_sales_and_production_at_the_same_moment_do_not_block_each_other_or_deadlock(client):
    from app.services import production, sales

    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 20)
    party = _party(client)
    for _ in range(10):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    errors, done = [], []
    barrier = threading.Barrier(20)

    def worker(kind):
        db = database.write_session()
        try:
            barrier.wait()
            if kind == "sale":
                sales.post_sale(db, doc_date=date.today(), party_id=party["id"], part_id=item["part_id"], qty=1, rate=10)
            else:
                production.post_production(db, item_id=item["id"], qty=1, doc_date=date.today())
            db.commit()
            done.append(kind)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            errors.append(repr(exc))
        finally:
            db.close()

    threads = [threading.Thread(target=worker, args=("sale" if i % 2 else "prod",)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(done) == 20
    assert _numbers(client, "/api/production") == [f"PRD-{n:06d}" for n in range(1, 21)]
    assert _numbers(client, "/api/sales") == [f"SAL-{n:06d}" for n in range(1, 11)]
    _assert_in_step()


# ---------- backup / restore ----------

def _pg_tools():
    from app import backup

    try:
        backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")


def _stop():
    database.state.engine.dispose()
    if database.state.write_engine is not database.state.engine:
        database.state.write_engine.dispose()


def test_restoring_a_backup_puts_the_counters_back_in_step(client, tmp_path):
    """Backup after SAL-1..2 and PRD-1..2; make more; restore; the next numbers are SAL-3 and PRD-3 again."""
    from app import backup

    if ON_POSTGRES:
        _pg_tools()
    url = database.state.url
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 6)
    party = _party(client)
    for _ in range(2):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
        _sell_one(client, party, item["part_id"])
    saved = backup.backup(tmp_path / "backups", keep=0, url=url)
    for _ in range(3):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
        _sell_one(client, party, item["part_id"])
    assert _numbers(client, "/api/sales")[-1] == "SAL-000005"

    _stop()
    backup.restore(saved, url=url, safety_dir=tmp_path / "backups")
    database.configure(url)
    log_in(client, "owner")
    _assert_in_step()
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000003"
    assert _sell_one(client, party, item["part_id"]).json()["number"] == "SAL-000003"
    _assert_in_step()


@pytest.mark.skipif(not ON_POSTGRES, reason="pg_dump / pg_restore: PostgreSQL only")
def test_restoring_a_backup_from_before_0006_numbers_on_from_the_restored_documents(client, tmp_path):
    from alembic import command

    from app import backup

    _pg_tools()
    url = database.state.url
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 6)
    party = _party(client)
    for _ in range(3):
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
        _sell_one(client, party, item["part_id"])
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0005")
    old = backup.backup(tmp_path / "old", keep=0, url=url)
    command.upgrade(cfg, "head")
    database.configure(url)
    log_in(client, "owner")
    for _ in range(2):  # more documents after the backup, they will be gone
        client.post("/api/production", json={"item_id": item["id"], "qty": 1})
    _stop()
    backup.restore(old, url=url, safety_dir=tmp_path / "backups")
    database.configure(url)
    log_in(client, "owner")
    _assert_in_step()
    assert _numbers(client, "/api/production") == [f"PRD-{n:06d}" for n in range(1, 4)]
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000004"
    assert _sell_one(client, party, item["part_id"]).json()["number"] == "SAL-000004"


# ---------- migration 0006 ----------

def test_migration_0006_down_and_up_on_an_empty_database(empty_client):
    from alembic import command

    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0005")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert not _has_table(conn, "doc_counters")
            assert "doc_no" not in _columns(conn, "sales") and "doc_no" not in _columns(conn, "production_orders")
    finally:
        engine.dispose()
    command.upgrade(cfg, "head")
    database.configure(url)
    _assert_in_step()
    db = database.write_session()
    try:
        assert {r.name: r.last_value for r in db.execute(select(DocCounter)).scalars()} == {"PRD": 0, "SAL": 0}
    finally:
        db.close()


def _has_table(conn, name):
    from sqlalchemy import inspect

    return name in inspect(conn).get_table_names()


def _columns(conn, table):
    from sqlalchemy import inspect

    return {c["name"] for c in inspect(conn).get_columns(table)}


@pytest.mark.xfail(
    bool(TEST_DATABASE_URL), strict=True,
    reason="Known and documented (docs/DECISIONS.md, 4 Oct 2026): stepping back below migration 0006 once documents "
           "exist renumbers them, so it must never be done. 0006 already ran on the Mac and can't be edited "
           "(CLAUDE.md). Only PostgreSQL loses row ids on failed saves, so only there do ids and numbers differ.",
)
def test_migration_0006_down_and_up_keeps_the_numbers_people_have_seen(client):
    """Make documents after 0006 so that ids and numbers differ (a failed save on PostgreSQL burns an id),
    then step back to 0005 and up again. The numbers already printed must not change."""
    from alembic import command

    from app.services import sales

    url = database.state.url
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 3)
    client.post("/api/production", json={"item_id": item["id"], "qty": 3})
    party = _party(client)
    _sell_one(client, party, item["part_id"])
    original = sales.post_movements
    sales.post_movements = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        with pytest.raises(RuntimeError):
            _sell_one(client, party, item["part_id"])
    finally:
        sales.post_movements = original
    _sell_one(client, party, item["part_id"])
    before = _numbers(client, "/api/sales")
    assert before == ["SAL-000001", "SAL-000002"]

    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0005")
    command.upgrade(cfg, "head")
    database.configure(url)
    log_in(client, "owner")
    assert _numbers(client, "/api/sales") == before


def test_a_database_built_from_migrations_matches_the_models(empty_client):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.database import Base

    engine = create_engine(database.state.url)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()
    assert diff == [], diff


# ---------- roles ----------

def test_every_role_that_records_gets_numbers_from_the_same_counters(client):
    """Floor records production and sets; Accounts records sales; Viewer is refused and takes no number."""
    for role in ("accounts", "floor", "viewer"):
        add_user(role, role)
    floor, accounts, viewer = client_as("floor"), client_as("accounts"), client_as("viewer")
    item = client.get("/api/items").json()[0]
    _stock_up(client, item["id"], 3)
    party = _party(client)
    assert floor.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000001"
    assert viewer.post("/api/production", json={"item_id": item["id"], "qty": 1}).status_code == 403
    assert accounts.post("/api/production", json={"item_id": item["id"], "qty": 1}).status_code == 403
    assert client.post("/api/production", json={"item_id": item["id"], "qty": 1}).json()["number"] == "PRD-000002"
    assert floor.post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 1, "rate": 1}).status_code == 403
    assert viewer.post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 1, "rate": 1}).status_code == 403
    assert _sell_one(accounts, party, item["part_id"]).json()["number"] == "SAL-000001"
    _assert_in_step()
