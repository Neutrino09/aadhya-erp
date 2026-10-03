"""The audit trail (Phase 1, task 3): who did what and when, for every change; never editable."""
import io

import openpyxl
import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DatabaseError

from app import audit as trail
from app import database
from app.main import app
from app.models import AuditEntry

from conftest import PASSWORD, TEST_DATABASE_URL, add_user, client_as
from test_roles import _all_routes

# Routes that change nothing (they only check stock), and the two login routes, which write their
# own audit rows because nobody is logged in yet when they start.
NO_CHANGE = {("POST", "/api/production/check"), ("POST", "/api/sets/{set_id}/check")}
OWN_AUDIT = {("POST", "/api/auth/login"), ("POST", "/api/auth/logout")}


def entries(**where):
    db = database.state.read_session()
    try:
        stmt = select(AuditEntry).order_by(AuditEntry.id)
        for k, v in where.items():
            stmt = stmt.where(getattr(AuditEntry, k) == v)
        return list(db.execute(stmt).scalars())
    finally:
        db.close()


def last(action):
    found = entries(action=action)
    assert found, f"no audit entry '{action}'"
    return found[-1]


def test_every_route_that_changes_data_records_itself():
    for route in _all_routes(app.routes):
        if not route.path.startswith("/api/"):
            continue
        for method in route.methods - {"GET", "HEAD"}:
            if (method, route.path) in NO_CHANGE | OWN_AUDIT:
                continue
            calls = {getattr(dep.call, "writes_audit", False) for dep in route.dependant.dependencies}
            assert True in calls, f"{method} {route.path} changes data but has no audit: Audit = Depends(auditor)"


def test_trail_areas_and_formatting():
    assert trail.qty("1234567.5000") == "12,34,567.5" and trail.qty("12") == "12" and trail.qty("0.125") == "0.125"
    assert trail.money("123456.5") == "Rs 1,23,456.50" and trail.money(0) == "Rs 0.00"
    assert trail.money("12.125") == "Rs 12.13"  # half up, like the rest of the app
    assert trail.rate("0.0625") == "Rs 0.0625" and trail.rate("1200") == "Rs 1,200" and trail.rate(155.5) == "Rs 155.5"
    from datetime import date
    assert trail.day(date(2026, 10, 3)) == "03 Oct 2026"
    assert trail.qty("-48") == "-48"


@pytest.fixture
def team(client):
    for role in ("accounts", "floor", "viewer"):
        add_user(role, role)
    return {"owner": client, "accounts": client_as("accounts"), "floor": client_as("floor"), "viewer": client_as("viewer")}


def _first_line(c):
    item = c.get("/api/items").json()[0]
    return item, c.get(f"/api/items/{item['id']}").json()["lines"]


# ---------- each kind of change ----------

def test_logins_and_logouts_are_recorded(team):
    login = [e for e in entries(action="login.in") if e.username == "floor"]
    assert login and login[-1].role == "floor" and login[-1].summary == "Floor logged in"
    assert team["floor"].post("/api/auth/logout").status_code == 200
    out = last("login.out")
    assert out.username == "floor" and out.user_id == login[-1].user_id


def test_stock_in_by_floor_has_who_what_and_no_rate(team):
    item, lines = _first_line(team["owner"])
    r = team["floor"].post("/api/inventory/receipt", json={"part_id": lines[0]["part_id"], "qty": 1500, "reference": "GRN-77"})
    assert r.status_code == 201
    e = last("stock.in")
    assert (e.username, e.role, e.area, e.entity_id) == ("floor", "floor", "stock", lines[0]["part_id"])
    assert f"+1,500 " in e.summary and lines[0]["part_no"] in e.summary and "GRN-77" in e.summary
    assert "rate" not in e.summary.lower() and e.details["rate"] is None and e.details["qty"] == "1500"
    assert e.ip  # where from


def test_stock_in_with_rate_by_accounts(team):
    _, lines = _first_line(team["owner"])
    team["accounts"].post("/api/inventory/receipt", json={"part_id": lines[0]["part_id"], "qty": 10, "rate": 155.5})
    e = last("stock.in")
    assert e.username == "accounts" and "rate Rs 155.5." in e.summary and e.details["rate"] == "155.5"  # exact, no float


def test_count_correction_settings_and_import(team):
    _, lines = _first_line(team["owner"])
    pid, part_no = lines[0]["part_id"], lines[0]["part_no"]
    team["floor"].post("/api/inventory/adjust", json={"part_id": pid, "counted_qty": 7, "reason": "Weekly count"})
    e = last("stock.count")
    assert e.username == "floor" and "counted 7" in e.summary and "(+7)" in e.summary and "Weekly count" in e.summary

    old_rate = next(r for r in team["owner"].get("/api/inventory").json() if r["part_id"] == pid)["rate"]
    old = trail.jsonable(__import__("decimal").Decimal(str(old_rate)))
    team["accounts"].put(f"/api/inventory/{pid}/settings", json={"rate": 40})
    e = last("stock.settings")
    assert e.username == "accounts" and e.details["changed"] == {"rate": [old, "40"]} and f"Rate: {old} -> 40" in e.summary
    team["owner"].put(f"/api/inventory/{pid}/settings", json={"min_level": 20, "critical_level": 5})
    assert last("stock.settings").details["changed"] == {"min_level": ["0", "20"], "critical_level": ["0", "5"]}

    wb = openpyxl.Workbook()
    wb.active.append(["Part No.", "Counted Qty"])
    wb.active.append([part_no, 9])
    buf = io.BytesIO()
    wb.save(buf)
    before = len(entries(action="stock.import"))
    team["floor"].post("/api/inventory/import?dry_run=true", files={"file": ("count.xlsx", buf.getvalue())})
    assert len(entries(action="stock.import")) == before  # a trial run changes nothing and records nothing
    team["floor"].post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", buf.getvalue())})
    e = last("stock.import")
    assert e.username == "floor" and "1 adjusted" in e.summary
    assert e.details["changes"] == [{"part_no": part_no, "counted": "9", "change": "2"}]


def test_production_set_and_sale(team):
    owner = team["owner"]
    item, lines = _first_line(owner)
    for line in lines:
        owner.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 3})
    rh = owner.get("/api/items").json()[1]
    for line in owner.get(f"/api/items/{rh['id']}").json()["lines"]:
        owner.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 3})

    assert team["floor"].post("/api/production", json={"item_id": item["id"], "qty": 1, "note": "Shift 1"}).status_code == 201
    e = last("production.item")
    assert e.username == "floor" and "PRD-000001" in e.summary and f"1 × {item['item_code']}" in e.summary

    t2 = next(s for s in owner.get("/api/sets").json() if s["code"] == "T2-SET")
    assert team["floor"].post(f"/api/sets/{t2['id']}/record", json={"count": 1}).status_code == 201
    e = last("production.set")
    assert e.username == "floor" and "1 × T2-SET" in e.summary and e.details["orders"] == ["PRD-000002", "PRD-000003"]

    party = owner.post("/api/parties", json={"party_code": "FML", "party_name": "Force Motors", "party_type": "Customer"}).json()
    assert last("party.create").summary.startswith("Created party FML · Force Motors")
    r = team["accounts"].post("/api/sales", json={"party_id": party["id"], "part_id": item["part_id"], "qty": 1, "rate": 25382})
    assert r.status_code == 201
    e = last("sale.create")
    assert e.username == "accounts" and e.area == "sale"
    assert "SAL-000001" in e.summary and "Force Motors" in e.summary and "Rs 25,382.00" in e.summary


def test_a_refused_change_records_nothing(team):
    item, _ = _first_line(team["owner"])
    before = len(entries())
    r = team["floor"].post("/api/production", json={"item_id": item["id"], "qty": 100})
    assert r.status_code == 409  # Insufficient Stock
    assert team["viewer"].post("/api/inventory/adjust", json={"part_id": 1, "counted_qty": 1, "reason": "x"}).status_code == 403
    assert len(entries()) == before


def test_master_data_edits_record_old_and_new(team):
    owner = team["owner"]
    part = owner.post("/api/parts", json={"part_no": "AUD-1", "part_name": "Audit Bracket", "category": "Hardware", "unit": "Nos"}).json()
    assert last("part.create").details["part_no"] == "AUD-1"
    team["accounts"].put(f"/api/parts/{part['id']}", json={"part_no": "AUD-1", "part_name": "Audit Bracket v2",
                                                             "category": "Hardware", "unit": "Nos"})
    e = last("part.update")
    assert e.username == "accounts" and e.details["changed"] == {"part_name": ["Audit Bracket", "Audit Bracket v2"]}
    assert "Part Name: Audit Bracket -> Audit Bracket v2" in e.summary
    owner.post(f"/api/parts/{part['id']}/status", json={"status": "Inactive"})
    assert last("part.status").summary == "Part AUD-1: Active -> Inactive"
    owner.delete(f"/api/parts/{part['id']}")
    assert last("part.delete").details["part_name"] == "Audit Bracket v2"

    item, lines = _first_line(owner)
    line = lines[0]
    owner.put(f"/api/items/{item['id']}/lines/{line['id']}", json={**{k: line[k] for k in ("part_id", "sr_no", "component_name",
              "material", "remark")}, "qty": line["qty"] * 2, "rate": line["rate"]})
    e = last("item.line_edit")
    assert list(e.details["changed"]) == ["qty"] and line["part_no"] in e.summary

    t2 = next(s for s in owner.get("/api/sets").json() if s["code"] == "T2-SET")
    owner.put(f"/api/sets/{t2['id']}", json={"code": "T2-SET", "name": "T2 hatrack pair", "notes": t2["notes"],
                                            "lines": [{"item_id": l["item_id"], "qty": l["qty"]} for l in t2["lines"]]})
    assert last("set.update").details["changed"] == {"name": [t2["name"], "T2 hatrack pair"]}

    owner.post("/api/fields", json={"entity": "part", "label": "Drawing No.", "type": "text"})
    assert last("settings.column_add").summary == "Added column 'Drawing No.' (text) to Part Master"


def test_user_changes_are_recorded(team):
    owner = team["owner"]
    u = owner.post("/api/users", json={"username": "ravi", "full_name": "Ravi Kumar", "role": "floor",
                                       "password": "temporary-pass-1"}).json()
    e = last("user.create")
    assert e.username == "owner" and e.summary == "Added user ravi (Ravi Kumar) as Floor"
    assert "temporary-pass-1" not in str(e.details) and "temporary-pass-1" not in e.summary  # never a password
    owner.put(f"/api/users/{u['id']}", json={"full_name": "Ravi Kumar", "role": "accounts", "is_active": True})
    assert last("user.update").details["changed"] == {"role": ["floor", "accounts"]}
    owner.post(f"/api/users/{u['id']}/password", json={"password": "another-pass-12"})
    assert "Reset the password of ravi" in last("user.reset").summary
    team["viewer"].post("/api/auth/password", json={"current_password": PASSWORD, "new_password": "viewer-new-pass"})
    e = last("login.password")
    assert e.username == "viewer" and "viewer-new-pass" not in str(e.details)


def test_server_command_is_recorded_as_server(anon, monkeypatch):
    from app import create_owner
    from app.config import settings

    monkeypatch.setattr(settings, "database_url", database.state.url)
    monkeypatch.setattr(database, "configure", lambda url: None)
    monkeypatch.setenv("OWNER_PASSWORD", "first-owner-pass")
    create_owner.main(["--username", "aadish", "--name", "Aadish Jain"])
    e = last("user.create")
    assert e.user_id is None and e.username == "server" and "created owner aadish" in e.summary
    create_owner.main(["--username", "aadish", "--reset"])
    assert last("user.reset").username == "server"


# ---------- nobody can change the trail ----------

def test_the_database_refuses_to_change_or_delete_audit_rows(team):
    assert entries()
    for statement in (update(AuditEntry).values(summary="nothing happened"), delete(AuditEntry)):
        db = database.write_session()
        try:
            with pytest.raises(DatabaseError, match="can't be changed or deleted"):
                db.execute(statement)
                db.commit()
            db.rollback()
        finally:
            db.close()
    assert not [e for e in entries() if e.summary == "nothing happened"]


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="TRUNCATE: PostgreSQL only")
def test_truncate_is_refused_too(team):
    db = database.write_session()
    try:
        with pytest.raises(DatabaseError, match="can't be changed or deleted"):
            db.execute(text("TRUNCATE audit_log"))
        db.rollback()
    finally:
        db.close()
    assert entries()


def test_no_route_changes_the_trail():
    for route in _all_routes(app.routes):
        if route.path.startswith("/api/audit"):
            assert route.methods <= {"GET", "HEAD"}, route.path


# ---------- reading it (owner only) ----------

def test_owner_reads_and_filters_the_trail(team):
    owner = team["owner"]
    _, lines = _first_line(owner)
    for i in range(5):
        team["floor"].post("/api/inventory/receipt", json={"part_id": lines[0]["part_id"], "qty": i + 1, "reference": f"GRN-{i}"})
    for role in ("accounts", "floor", "viewer"):
        assert team[role].get("/api/audit").status_code == 403

    page = owner.get("/api/audit?limit=3").json()
    assert len(page["entries"]) == 3 and page["more"] is True
    assert page["entries"][0]["summary"].startswith("Stock In: +5 ")  # newest first
    older = owner.get(f"/api/audit?limit=3&before_id={page['entries'][-1]['id']}").json()
    assert older["entries"][0]["id"] < page["entries"][-1]["id"]

    floor_id = next(u["id"] for u in owner.get("/api/users").json() if u["username"] == "floor")
    mine = owner.get(f"/api/audit?user_id={floor_id}&area=stock").json()["entries"]
    assert len(mine) == 5 and all(e["username"] == "floor" and e["area_label"] == "Stock" for e in mine)
    assert len(owner.get("/api/audit?q=GRN-3").json()["entries"]) == 1
    from datetime import datetime

    from app.routers.audit import IST

    today = datetime.fromisoformat(owner.get("/api/audit").json()["entries"][0]["at"]).astimezone(IST).date().isoformat()
    assert owner.get(f"/api/audit?date_from={today}&date_to={today}&area=stock").json()["entries"]
    assert owner.get("/api/audit?date_from=2001-01-01&date_to=2001-01-02").json()["entries"] == []
    assert owner.get("/api/audit?area=nonsense").status_code == 422


# ---------- after the review of task 3 ----------

def test_imports_record_which_rows_changed(team):
    owner = team["owner"]
    parts = owner.get("/api/parts").json()
    target = next(p for p in parts if p["part_no"] == "AP10001")
    wb = openpyxl.Workbook()
    wb.active.append(["Part No.", "Part Name", "Category", "Unit"])
    wb.active.append(["AP10001", "Vertical Support (new)", target["category"], target["unit"]])
    wb.active.append(["IMP-NEW-1", "Imported Part", "Hardware", "Nos"])
    buf = io.BytesIO()
    wb.save(buf)
    r = team["accounts"].post("/api/parts/import?dry_run=false", files={"file": ("parts.xlsx", buf.getvalue())})
    assert r.status_code == 200 and r.json()["error_count"] == 0, r.text
    e = last("part.import")
    assert e.username == "accounts" and e.details["new_parts"] == ["IMP-NEW-1"]
    assert e.details["changed_parts"] == [{"part_no": "AP10001",
                                           "changed": {"part_name": [target["part_name"], "Vertical Support (new)"]}}]

    wb = openpyxl.Workbook()
    wb.active.append(["Part No.", "Counted Qty", "Rate"])
    wb.active.append(["AP10001", 4, 61.25])
    buf = io.BytesIO()
    wb.save(buf)
    team["owner"].post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", buf.getvalue())})
    e = last("stock.import")
    [change] = e.details["settings_changes"]
    assert change["part_no"] == "AP10001" and change["changed"]["rate"][1] == "61.25"


def test_search_takes_percent_and_underscore_literally(team):
    owner = team["owner"]
    owner.post("/api/parts", json={"part_no": "PCT_1", "part_name": "100% cotton", "category": "Hardware", "unit": "Nos"})
    hits = owner.get("/api/audit?q=100%25").json()["entries"]  # "100%"
    assert [h["action"] for h in hits] == ["part.create"]
    assert owner.get("/api/audit?q=PCT_1").json()["entries"]
    assert owner.get("/api/audit?q=PCTx1").json()["entries"] == []


def test_starter_data_is_recorded(client):
    e = last("system.seed")
    assert e.username == "server" and e.user_id is None and "T2 starter data" in e.summary


def _restore_setup(url):
    from app import backup

    try:
        backup._pg_tool("pg_dump"), backup._pg_tool("pg_restore")
    except SystemExit:
        pytest.skip("pg_dump / pg_restore are not installed")
    database.state.engine.dispose()


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="pg_dump / pg_restore: PostgreSQL only")
def test_restoring_a_backup_from_before_the_audit_trail_works_and_is_recorded(client, tmp_path):
    """Review of task 3, blocker: a backup taken before migration 0005 restored over a 0005 database."""
    from alembic import command

    from app import backup, migrate

    url = database.state.url
    _restore_setup(url)
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0004")  # the database as the version before this one had it
    old = backup.backup(tmp_path / "old", keep=0, url=url)
    command.upgrade(cfg, "head")    # this version, with the audit trail and its guard function

    aside = backup.restore(old, url=url, safety_dir=tmp_path / "backups")  # used to fail at the upgrade step
    assert aside.is_file()
    database.configure(url)
    e = last("system.restore")
    assert e.username == "server" and old.name in e.summary and str(aside) in e.summary
    db = database.write_session()
    try:  # the guard is back and works
        with pytest.raises(DatabaseError, match="can't be changed or deleted"):
            db.execute(delete(AuditEntry))
            db.commit()
        db.rollback()
    finally:
        db.close()
    migrate.upgrade(url)  # the next start of the app: nothing left to do, no error
