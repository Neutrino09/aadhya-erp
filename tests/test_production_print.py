"""Production history for printing: who recorded each run, and a period filter (Aadish, 13 Oct 2026)."""
import pytest

from conftest import add_user, client_as


@pytest.fixture
def team(client):
    add_user("flo", "floor")
    add_user("acc", "accounts")
    add_user("vie", "viewer")
    owner = client
    items = owner.get("/api/items").json()
    lines = owner.get(f"/api/items/{items[0]['id']}").json()["lines"]
    for line in lines:  # enough stock for several runs
        assert owner.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 20, "rate": 1}).status_code == 201
    # the RH hatrack needs the same parts again
    for line in owner.get(f"/api/items/{items[1]['id']}").json()["lines"]:
        owner.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": line["qty"] * 20, "rate": 1})
    t2 = next(s for s in owner.get("/api/sets").json() if s["code"] == "T2-SET")
    return {"owner": owner, "floor": client_as("flo"), "accounts": client_as("acc"), "viewer": client_as("vie"),
            "item": items[0]["id"], "set": t2["id"]}


def test_a_run_remembers_who_recorded_it_by_name(team):
    team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05", "note": "single"})
    team["owner"].post(f"/api/sets/{team['set']}/record", json={"count": 2, "doc_date": "2026-10-06"})
    rows = team["owner"].get("/api/production").json()
    single = [r for r in rows if r["note"] == "single"][0]
    assert single["recorded_by"] == "Flo"
    set_rows = [r for r in rows if r["set_code"] == "T2-SET"]
    assert len(set_rows) == 2 and {r["recorded_by"] for r in set_rows} == {"Owner"}
    detail = team["owner"].get(f"/api/production/{single['id']}").json()
    assert detail["recorded_by"] == "Flo"


def test_the_name_stays_as_it_was_when_the_person_is_renamed_later(team):
    team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"})
    users = {u["username"]: u["id"] for u in team["owner"].get("/api/users").json()}
    r = team["owner"].put(f"/api/users/{users['flo']}", json={"full_name": "Himanshu Kumar", "role": "floor", "is_active": True})
    assert r.status_code == 200
    assert team["owner"].get("/api/production").json()[0]["recorded_by"] == "Flo"


def _record_days(team):
    for day in ("2026-09-30", "2026-10-01", "2026-10-02", "2026-10-03"):
        assert team["owner"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": day}).status_code == 201


@pytest.mark.parametrize("params, days", [
    ({"date_from": "2026-10-01", "date_to": "2026-10-02"}, {"2026-10-01", "2026-10-02"}),      # both ends included
    ({"date_from": "2026-10-02"}, {"2026-10-02", "2026-10-03"}),                               # only from
    ({"date_to": "2026-09-30"}, {"2026-09-30"}),                                               # only to
    ({"date_from": "2026-10-03", "date_to": "2026-10-03"}, {"2026-10-03"}),                    # one day
    ({"date_from": "2027-01-01", "date_to": "2027-01-31"}, set()),                             # nothing in the period
    ({}, {"2026-09-30", "2026-10-01", "2026-10-02", "2026-10-03"}),                            # no filter: as before
])
def test_the_history_can_be_limited_to_a_period(team, params, days):
    _record_days(team)
    for role in ("owner", "floor", "accounts"):
        rows = team[role].get("/api/production", params=params).json()
        assert {r["doc_date"] for r in rows} == days, (role, params)


def test_a_wrong_period_is_refused_in_plain_words(team):
    _record_days(team)
    r = team["owner"].get("/api/production", params={"date_from": "2026-10-05", "date_to": "2026-10-01"})
    assert r.status_code == 422 and r.json()["detail"] == "The 'from' date is after the 'to' date"
    for bad in ({"date_from": "yesterday"}, {"date_to": "2026-13-45"}, {"limit": 5001}, {"limit": 0}):
        assert team["owner"].get("/api/production", params=bad).status_code == 422, bad
    assert team["owner"].get("/api/production", params={"limit": 5000}).status_code == 200


def test_the_limit_still_applies_to_a_period(team):
    _record_days(team)
    rows = team["owner"].get("/api/production", params={"date_from": "2026-09-01", "date_to": "2026-10-31", "limit": 2}).json()
    assert len(rows) == 2


def test_viewer_still_cannot_read_the_history(team):
    assert team["viewer"].get("/api/production", params={"date_from": "2026-10-01"}).status_code == 403


def test_runs_recorded_before_the_change_show_an_empty_name(team):
    from app import database
    from app.models import ProductionOrder

    team["owner"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-01"})
    db = database.write_session()
    try:
        db.query(ProductionOrder).update({"recorded_by": ""})  # as every run was before migration 0009
        db.commit()
    finally:
        db.close()
    assert team["owner"].get("/api/production").json()[0]["recorded_by"] == ""


def test_the_history_for_floor_has_no_money(team):
    from app.permissions import HIDDEN_KEYS
    from test_roles import _walk_keys

    team["owner"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-01"})
    rows = team["floor"].get("/api/production", params={"date_from": "2026-10-01"}).json()
    assert rows and not set(_walk_keys(rows)) & HIDDEN_KEYS


# ---------- more edge cases (tester, 13 Oct 2026) ----------

def test_floor_and_accounts_can_read_one_run_and_see_who_recorded_it(team):
    team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"})
    run_id = team["owner"].get("/api/production").json()[0]["id"]
    for role in ("floor", "accounts", "owner"):
        r = team[role].get(f"/api/production/{run_id}")
        assert r.status_code == 200 and r.json()["recorded_by"] == "Flo", role
    assert team["viewer"].get(f"/api/production/{run_id}").status_code == 403


def test_accounts_reads_but_cannot_record_and_floor_detail_has_no_money(team):
    from app.permissions import HIDDEN_KEYS
    from test_roles import _walk_keys

    body = {"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"}
    assert team["accounts"].post("/api/production", json=body).status_code == 403  # server refuses, not only hidden
    assert team["accounts"].post(f"/api/sets/{team['set']}/record", json={"count": 1}).status_code == 403
    assert team["viewer"].post("/api/production", json=body).status_code == 403
    assert team["owner"].get("/api/production").json() == []  # nothing was used
    assert team["owner"].post("/api/production", json=body).status_code == 201
    run_id = team["floor"].get("/api/production").json()[0]["id"]
    detail = team["floor"].get(f"/api/production/{run_id}").json()
    assert detail["recorded_by"] == "Owner"
    assert not set(_walk_keys(detail)) & HIDDEN_KEYS


def test_recorded_by_in_the_post_response_itself(team):
    r = team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"})
    assert r.status_code == 201 and r.json()["recorded_by"] == "Flo"


def test_a_set_of_three_records_the_name_on_every_run_and_the_period_filter_keeps_both_runs(team):
    r = team["floor"].post(f"/api/sets/{team['set']}/record", json={"count": 3, "doc_date": "2026-10-07"})
    assert r.status_code == 201
    rows = team["owner"].get("/api/production", params={"date_from": "2026-10-07", "date_to": "2026-10-07"}).json()
    assert len(rows) == 2
    assert {x["recorded_by"] for x in rows} == {"Flo"}
    assert {x["set_count"] for x in rows} == {"3.0000"} or {float(x["set_count"]) for x in rows} == {3.0}
    assert all(float(x["qty"]) == 3.0 for x in rows)


def test_a_refused_run_leaves_no_history_and_uses_no_number(team):
    before = team["owner"].get("/api/production").json()
    r = team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 100000, "doc_date": "2026-10-05"})
    assert r.status_code in (409, 422) and "Insufficient Stock" in r.text
    assert team["owner"].get("/api/production").json() == before
    ok = team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"})
    assert ok.status_code == 201 and ok.json()["number"].endswith(f"{len(before) + 1:06d}")  # no gap


def test_the_period_filter_matches_the_document_date_not_the_day_it_was_entered(team):
    team["owner"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2020-01-15"})
    assert len(team["owner"].get("/api/production", params={"date_from": "2020-01-01", "date_to": "2020-01-31"}).json()) == 1
    assert team["owner"].get("/api/production", params={"date_from": "2026-01-01"}).json() == []


def test_a_name_longer_than_the_column_is_cut_not_refused(team):
    users = {u["username"]: u["id"] for u in team["owner"].get("/api/users").json()}
    long_name = "N" * 119 + "X" * 5
    r = team["owner"].put(f"/api/users/{users['flo']}", json={"full_name": long_name, "role": "floor", "is_active": True})
    if r.status_code != 200:
        pytest.skip("the user form already refuses names this long")
    team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-05"})
    assert len(team["owner"].get("/api/production").json()[0]["recorded_by"]) <= 120


def test_production_has_no_cancel_or_reverse_route(team):
    # the app has no cancel/reverse for production today: if one is added, its tests must be added too
    from app.routers.production import router

    paths = {r.path for r in router.routes}
    assert paths == {"/api/production", "/api/production/check", "/api/production/{order_id}"}


# ---------- migration 0009 ----------

def _stop():
    from app import database

    database.state.engine.dispose()
    if database.state.write_engine is not database.state.engine:
        database.state.write_engine.dispose()


def _prod_cols(url):
    from sqlalchemy import create_engine, inspect

    eng = create_engine(url)
    try:
        return {c["name"]: c for c in inspect(eng).get_columns("production_orders")}
    finally:
        eng.dispose()


def test_migration_0009_down_drops_the_column_and_up_again_keeps_the_runs_with_empty_names(team):
    from alembic import command
    from sqlalchemy import create_engine, text

    from app import database, migrate
    from conftest import log_in

    team["floor"].post("/api/production", json={"item_id": team["item"], "qty": 2, "doc_date": "2026-10-05", "note": "keep me"})
    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)
    command.downgrade(cfg, "0008")
    assert "recorded_by" not in _prod_cols(url)
    eng = create_engine(url)
    try:
        with eng.connect() as conn:
            rows = conn.execute(text("select doc_no, note from production_orders")).all()
    finally:
        eng.dispose()
    assert len(rows) == 1 and rows[0][1] == "keep me"
    command.upgrade(cfg, "head")
    col = _prod_cols(url)["recorded_by"]
    assert col["nullable"] is False
    database.configure(url)
    log_in(team["owner"], "owner")
    runs = team["owner"].get("/api/production").json()
    assert len(runs) == 1 and runs[0]["recorded_by"] == "" and runs[0]["note"] == "keep me"
    # a new run after the upgrade works and is named
    r = team["owner"].post("/api/production", json={"item_id": team["item"], "qty": 1, "doc_date": "2026-10-06"})
    assert r.status_code == 201 and r.json()["recorded_by"] == "Owner"


def test_migration_0009_models_and_migrations_agree_on_recorded_by(empty_client):
    from sqlalchemy import create_engine, inspect

    from app import database
    from app.models import ProductionOrder

    eng = create_engine(database.state.url)
    try:
        col = {c["name"]: c for c in inspect(eng).get_columns("production_orders")}["recorded_by"]
    finally:
        eng.dispose()
    model = ProductionOrder.__table__.c.recorded_by
    assert col["nullable"] == model.nullable is False
    assert getattr(col["type"], "length", None) == model.type.length == 120
