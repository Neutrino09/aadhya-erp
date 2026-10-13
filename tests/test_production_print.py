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
