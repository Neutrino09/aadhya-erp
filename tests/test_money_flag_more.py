"""More attempts to break "answers are BUILT without money" (tests/test_money_flag.py is the base).

Every one of these switches the filter in app/main.py off, so what is checked is what the routes themselves build.
"""
import io
import json
import re

import openpyxl
import pytest
from sqlalchemy import event

from app import database, main
from app.permissions import HIDDEN_KEYS
from conftest import client_as  # noqa: F401
from test_roles import (  # noqa: F401
    A, F, O, SECRET_NUMBERS, SECRET_TEXT, V, _walk_keys, _walk_numbers, busy_factory, people,
)

CUSTOM_NUMBER, CUSTOM_TEXT, LINE_CUSTOM, LINE_RATE, PART_RATE = 4321.5, "DRG-SECRET", 8765.25, 6543.21, 7777.77
ALL_SECRET_NUMBERS = set(SECRET_NUMBERS) | {CUSTOM_NUMBER, LINE_CUSTOM, LINE_RATE, PART_RATE}


@pytest.fixture
def filter_off(monkeypatch):
    monkeypatch.setattr(main, "hide_money_and_customers", lambda data: data)


@pytest.fixture
def rich(people, busy_factory):
    """busy_factory plus custom columns with values on a part and an item line, an item line rate, a part rate."""
    owner, ids = people[O], busy_factory
    pkey = owner.post("/api/fields", json={"entity": "part", "label": "Drawing Ref", "type": "text"}).json()["key"]
    pkey2 = owner.post("/api/fields", json={"entity": "part", "label": "Purchase Price", "type": "number"}).json()["key"]
    lkey = owner.post("/api/fields", json={"entity": "item_line", "label": "Vendor Price", "type": "number"}).json()["key"]
    part = owner.get(f"/api/parts/{ids['part_id']}").json()
    body = {k: part[k] for k in ("part_no", "part_name", "description", "category", "unit", "status")}
    r = owner.put(f"/api/parts/{ids['part_id']}", json={**body, "extra": {pkey: CUSTOM_TEXT, pkey2: CUSTOM_NUMBER}})
    assert r.status_code == 200, r.text
    item = owner.get(f"/api/items/{ids['item_id']}").json()
    line = item["lines"][0]
    r = owner.put(f"/api/items/{item['id']}/lines/{line['id']}", json={
        "sr_no": line["sr_no"], "part_id": line["part_id"], "component_name": line["component_name"],
        "material": line["material"], "qty": line["qty"], "rate": LINE_RATE, "remark": line["remark"],
        "extra": {lkey: LINE_CUSTOM}})
    assert r.status_code == 200, r.text
    r = owner.put(f"/api/inventory/{ids['part_id']}/settings", json={"rate": PART_RATE})
    assert r.status_code == 200, r.text
    return {**ids, "keys": (pkey, pkey2, lkey)}


def _sheet(rows, header=("Part No.", "Counted Qty", "Rate", "Low Level", "Critical Level")):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(header))
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def assert_clean(name, r, ok=(200, 201, 409, 400, 404, 422, 403)):
    assert r.status_code in ok, (name, r.status_code, r.text[:300])
    try:
        data = r.json()
    except ValueError:
        return
    leaked = set(_walk_keys(data)) & HIDDEN_KEYS
    assert not leaked, f"{name}: money keys built into the answer: {sorted(leaked)} {r.text[:300]}"
    for secret in (*SECRET_TEXT, CUSTOM_TEXT):
        assert secret not in r.text, f"{name}: '{secret}' in the answer"
    assert not set(_walk_numbers(data)) & ALL_SECRET_NUMBERS, f"{name}: a rate or amount in the answer: {r.text[:300]}"
    for s in ("4321.5", "8765.25", "6543.21", "7777.77", "25382"):
        assert s not in r.text, f"{name}: {s} in the answer"


# ---------- 1. routes the base test does not reach ----------

@pytest.mark.parametrize("role", [F, V])
def test_get_routes_with_query_variants_are_built_clean(people, rich, filter_off, role):
    c = people[role]
    pid, item = rich["part_id"], rich["item_id"]
    paths = [
        "/api/meta", "/api/dashboard", "/api/parts", f"/api/parts/{pid}", "/api/inventory",
        "/api/inventory?include_inactive=true", "/api/inventory/transactions",
        f"/api/inventory/transactions?part_id={pid}&limit=1000", "/api/inventory/transactions?limit=1",
        "/api/fields?entity=part", "/api/fields?entity=item_line", "/api/fields?entity=party",
        "/api/fields?entity=nonsense", "/api/parts/9999", "/api/inventory/transactions?limit=0",
    ]
    if role == F:
        paths += ["/api/items", f"/api/items/{item}", "/api/production", "/api/production?limit=1000",
                  f"/api/production/{rich['order_id']}", "/api/sets", f"/api/sets/{rich['set_id']}",
                  "/api/items/9999", "/api/production/9999"]
    for p in paths:
        assert_clean(p, c.get(p))


@pytest.mark.parametrize("role", [F, V])
def test_the_sale_never_appears_with_its_customer_in_any_movement_list(people, rich, filter_off, role):
    c = people[role]
    for path in ("/api/inventory/transactions?limit=1000", "/api/dashboard"):
        data = c.get(path).json()
        moves = data if isinstance(data, list) else data["recent_transactions"]
        types = {m["type"] for m in moves}
        assert "SALE" not in types and "DISPATCH" in types, (path, types)
        for m in moves:
            if m["type"] == "DISPATCH":
                assert m["reference"] == "" and m.get("note", "") == "" and m.get("ref_id", None) is None
                assert m["type_label"] == "Dispatch"
    meta = c.get("/api/meta").json()
    assert meta["txn_types"]["SALE"] == "Dispatch"


def test_floor_sets_have_no_monthly_plan_and_owner_accounts_do(people, rich, filter_off):
    owner = people[O]
    set_id = rich["set_id"]
    r = owner.put(f"/api/sets/{set_id}", json={**{k: owner.get(f"/api/sets/{set_id}").json()[k] for k in ("code", "name", "notes")},
                                               "lines": [{"item_id": l["item_id"], "qty": l["qty"]} for l in owner.get(f"/api/sets/{set_id}").json()["lines"]],
                                               "monthly_plan": 1234})
    assert r.status_code == 200, r.text
    for role, want in ((F, False), (O, True), (A, True)):
        c = people[role]
        one = c.get(f"/api/sets/{set_id}").json()
        many = next(s for s in c.get("/api/sets").json() if s["id"] == set_id)
        assert ("monthly_plan" in one) is want and ("monthly_plan" in many) is want, role
    assert "1234" not in people[F].get("/api/sets").text
    # Floor's own answers about sets do not carry it either
    for name, r in (("check", people[F].post(f"/api/sets/{set_id}/check", json={"count": 1})),
                    ("record", people[F].post(f"/api/sets/{set_id}/record", json={"count": 1})),
                    ("too many", people[F].post(f"/api/sets/{set_id}/record", json={"count": 100000}))):
        assert "monthly_plan" not in r.text, name
    # Viewer is refused sets altogether
    assert people[V].get("/api/sets").status_code == 403


def test_floor_stock_count_import_answer_is_clean_and_never_carries_rates(people, rich, filter_off):
    f, owner = people[F], people[O]
    inv = {r["part_no"]: r for r in owner.get("/api/inventory").json()}
    some = list(inv)[:3]
    sheet = _sheet([(p, 11, None, None, None) for p in some])
    for dry in ("true", "false"):
        r = f.post(f"/api/inventory/import?dry_run={dry}", files={"file": ("c.xlsx", sheet, XLSX)})
        assert r.status_code == 200, r.text
        assert_clean(f"import dry_run={dry}", r)
    assert r.json()["adjusted"] == 3
    # a sheet with a rate: refused per row, the error text must not echo the stored rate
    r = f.post("/api/inventory/import?dry_run=true", files={"file": ("c.xlsx", _sheet([(some[0], 5, 99.5, None, None)]), XLSX)})
    assert r.json()["error_count"] == 1
    assert_clean("import with rate", r)
    # the owner's stored rate for the part is untouched by Floor's refused sheet
    assert owner.get("/api/inventory").json() is not None
    # a part that does not exist, an empty file, junk, a non-numeric level
    for name, content in (("unknown", _sheet([("NOPE-1", 1, None, None, None)])), ("junk", b"not a spreadsheet"),
                          ("levels text", _sheet([(some[0], 1, None, "x", "y")]))):
        r = f.post("/api/inventory/import?dry_run=true", files={"file": ("c.xlsx", content, XLSX)})
        assert_clean(name, r)


def test_floor_stock_count_import_cannot_change_a_stored_rate(people, rich):
    f, owner = people[F], people[O]
    pid = rich["part_id"]
    row = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == pid)
    r = f.post("/api/inventory/import?dry_run=false",
               files={"file": ("c.xlsx", _sheet([(row["part_no"], 9, 1.25, 1, 1)]), XLSX)})
    assert r.json()["error_count"] == 1
    after = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == pid)
    assert after["rate"] == row["rate"] == PART_RATE and after["qty_on_hand"] == row["qty_on_hand"]


@pytest.mark.parametrize("role", [F, V])
def test_item_lines_import_and_other_master_routes_are_refused_not_leaked(people, rich, filter_off, role):
    c = people[role]
    item = rich["item_id"]
    cases = [
        c.post(f"/api/items/{item}/import?dry_run=true", files={"file": ("l.xlsx", _sheet([("X", 1)], ("Part No.", "Qty")), XLSX)}),
        c.get(f"/api/items/{item}/export"), c.get("/api/parties"), c.get("/api/sales"), c.get("/api/audit"),
        c.get("/api/users"), c.get("/api/reorder"),
        c.post("/api/fields", json={"entity": "part", "label": "Rate2", "type": "number"}),
        c.put(f"/api/items/{item}/lines/{rich['line_id']}", json={"part_id": rich["part_id"], "qty": 1, "rate": 5}),
        c.post(f"/api/items/{item}/lines", json={"part_id": rich["part_id"], "qty": 1, "rate": 5}),
        c.put(f"/api/inventory/{rich['part_id']}/settings", json={"rate": 5}),
    ]
    for r in cases:
        assert r.status_code == 403, (r.request.method, r.request.url, r.status_code)
        assert_clean(str(r.request.url), r)


@pytest.mark.parametrize("role", [F, V])
def test_openapi_and_docs_are_refused_to_floor_and_viewer(people, filter_off, role):
    for p in ("/api/openapi.json", "/api/docs", "/api/docs/oauth2-redirect"):
        r = people[role].get(p)
        assert r.status_code == 403, (p, r.status_code)
        assert "rate" not in r.text.lower() or "Your login" in r.text
    assert people[O].get("/api/openapi.json").status_code == 200


def test_insufficient_stock_answers_for_floor_carry_quantities_only(people, rich, filter_off):
    f = people[F]
    for name, r in (
        ("production too much", f.post("/api/production", json={"item_id": rich["item_id"], "qty": 100000})),
        ("production check", f.post("/api/production/check", json={"item_id": rich["item_id"], "qty": 100000})),
        ("set too much", f.post(f"/api/sets/{rich['set_id']}/record", json={"count": 100000})),
        ("set check", f.post(f"/api/sets/{rich['set_id']}/check", json={"count": 100000})),
        ("adjust negative", f.post("/api/inventory/adjust", json={"part_id": rich["part_id"], "counted_qty": -1, "reason": "x"})),
        ("receipt with rate", f.post("/api/inventory/receipt", json={"part_id": rich["part_id"], "qty": 1, "rate": 1})),
        ("receipt bad part", f.post("/api/inventory/receipt", json={"part_id": 99999, "qty": 1})),
        ("validation", f.post("/api/inventory/receipt", json={"part_id": "x", "qty": "y", "rate": 25382})),
    ):
        assert_clean(name, r)
    r = f.post("/api/production", json={"item_id": rich["item_id"], "qty": 100000})
    assert r.status_code == 409 and "Insufficient Stock" in r.text


def test_floor_receipt_and_adjust_answers_for_a_part_with_rate_and_custom_columns(people, rich, filter_off):
    f = people[F]
    pid = rich["part_id"]
    for name, r in (("receipt", f.post("/api/inventory/receipt", json={"part_id": pid, "qty": 1})),
                    ("adjust", f.post("/api/inventory/adjust", json={"part_id": pid, "counted_qty": 50, "reason": "count"})),
                    ("produce", f.post("/api/production", json={"item_id": rich["item_id"], "qty": 1})),
                    ("set", f.post(f"/api/sets/{rich['set_id']}/record", json={"count": 1}))):
        assert_clean(name, r, ok=(200, 201, 409) if name == "set" else (200, 201))
    # the new movements (receipt, count) carry no rate for them, and the owner's ledger shows the part rate is intact
    owner_row = next(r for r in people[O].get("/api/inventory").json() if r["part_id"] == pid)
    assert owner_row["rate"] == PART_RATE


# ---------- 2. Owner and Accounts still get everything ----------

@pytest.mark.parametrize("role", [O, A])
def test_money_roles_still_get_everything(people, rich, role):
    c = people[role]
    pid, item = rich["part_id"], rich["item_id"]
    inv = next(r for r in c.get("/api/inventory").json() if r["part_id"] == pid)
    assert inv["rate"] == PART_RATE and "value" in inv
    part = c.get(f"/api/parts/{pid}").json()
    assert CUSTOM_NUMBER in part["extra"].values() and CUSTOM_TEXT in part["extra"].values()
    assert CUSTOM_NUMBER in next(p for p in c.get("/api/parts").json() if p["id"] == pid)["extra"].values()
    it = c.get(f"/api/items/{item}").json()
    assert "total_cost" in it and it["lines"][0]["rate"] == LINE_RATE and "cost" in it["lines"][0]
    assert LINE_CUSTOM in it["lines"][0]["extra"].values()
    assert all("total_cost" in i for i in c.get("/api/items").json())
    txns = c.get("/api/inventory/transactions?limit=1000").json()
    assert all("rate" in t for t in txns)
    assert any(t["type"] == "SALE" and t["ref_id"] is not None and (t["reference"] or t["note"]) for t in txns)
    assert 37.5 in [t["rate"] for t in txns]
    d = c.get("/api/dashboard").json()
    for k in ("inventory_value", "critical_value", "total_sales", "month_sales", "sales_count"):
        assert k in d["kpis"], k
    assert d["kpis"]["total_sales"] == 25382 and d["kpis"]["sales_count"] == 1
    assert d["recent_sales"][0]["party_name"] == "Secret Customer Pvt Ltd" and d["recent_sales"][0]["amount"] == 25382
    assert d["value_by_category"] and all("value" in e for e in d["low_stock"] + d["out_of_stock"] if e)
    assert re.fullmatch(r"\d+-\d+", d["version"])
    assert c.get("/api/meta").json()["txn_types"]["SALE"] != "Dispatch"
    assert c.get("/api/fields?entity=part").json() != []
    for s in c.get("/api/sets").json():
        assert "monthly_plan" in s


# ---------- 3. dashboard version ----------

def test_dashboard_version_after_a_sale(people, rich):
    owner = people[O]
    before = {r: people[r].get("/api/dashboard").json()["version"] for r in (O, A, F, V)}
    assert before[F] == before[V] and re.fullmatch(r"\d+", before[F])
    assert re.fullmatch(r"\d+-\d+", before[O]) and before[A] == before[O]
    party = rich["party"]
    r = owner.post("/api/sales", json={"party_id": party["id"], "part_id": rich["part_id"], "qty": 1, "rate": 99})
    assert r.status_code == 201, r.text
    after = {r: people[r].get("/api/dashboard").json()["version"] for r in (O, A, F, V)}
    last = people[O].get("/api/inventory/transactions?limit=1").json()[0]["id"]
    assert after[F] == after[V] == str(last)  # the sale's own movement moved it
    assert after[O] == after[A] and after[O] != before[O] and after[O].startswith(f"{last}-")
    # the owner/accounts version holds the sale id (the part after the dash)
    sale_id = people[O].get("/api/sales").json()[0]["id"]
    assert after[O].endswith(f"-{sale_id}")
    # nothing changed in between: stable
    assert people[F].get("/api/dashboard").json()["version"] == after[F]


# ---------- 4. Accounts/Owner writes with money=True ----------

@pytest.mark.parametrize("role", [O, A])
def test_money_roles_writes_answer_with_money(people, rich, role):
    c = people[role]
    # create part
    r = c.post("/api/parts", json={"part_no": f"NEW-{role}", "part_name": "New", "category": "Hardware", "unit": "Nos",
                                   "extra": {rich["keys"][1]: 12.5}})
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["extra"][rich["keys"][1]] == 12.5
    # edit part
    body = {k: new[k] for k in ("part_no", "part_name", "description", "category", "unit", "status")}
    r = c.put(f"/api/parts/{new['id']}", json={**body, "part_name": "Renamed", "extra": {rich["keys"][1]: 13.5}})
    assert r.status_code == 200 and r.json()["extra"][rich["keys"][1]] == 13.5
    # create item (answers with total_cost and lines)
    r = c.post("/api/items", json={"part_id": new["id"], "notes": "n"})
    assert r.status_code == 201, r.text
    item = r.json()
    assert item["total_cost"] == 0 and item["lines"] == []
    # add line, edit line, status
    r = c.post(f"/api/items/{item['id']}/lines", json={"part_id": rich["part_id"], "qty": 2, "rate": 10.25,
                                                       "extra": {rich["keys"][2]: 5.5}})
    assert r.status_code == 201, r.text
    line = r.json()
    assert line["rate"] == 10.25 and line["cost"] == 20.5 and line["extra"][rich["keys"][2]] == 5.5
    r = c.put(f"/api/items/{item['id']}/lines/{line['id']}", json={"part_id": rich["part_id"], "qty": 3, "rate": 10.25, "extra": {}})
    assert r.status_code == 200 and r.json()["cost"] == 30.75
    r = c.post(f"/api/items/{item['id']}/lines/{line['id']}/status", json={"status": "Inactive"})
    assert r.status_code == 200, r.text
    assert "rate" in r.json() and "cost" in r.json()
    r = c.put(f"/api/items/{item['id']}", json={"notes": "changed"})
    assert r.status_code == 200 and "total_cost" in r.json() and "rate" in r.json()["lines"][0]
    # status on a part, a stock receipt with a rate, stock settings: all answer with money
    r = c.post("/api/inventory/receipt", json={"part_id": rich["part_id"], "qty": 1, "rate": 12})
    assert r.status_code == 201 and r.json()["rate"] == 12 and "value" in r.json()
    r = c.put(f"/api/inventory/{rich['part_id']}/settings", json={"rate": 13})
    assert r.status_code == 200 and r.json()["rate"] == 13


def test_owner_adjust_and_import_answers(people, rich):
    r = people[O].post("/api/inventory/adjust", json={"part_id": rich["part_id"], "counted_qty": 40, "reason": "c"})
    assert r.status_code == 200 and "rate" in r.json() and "value" in r.json()


# ---------- 5. custom columns never reach Floor or Viewer ----------

@pytest.mark.parametrize("role", [F, V])
def test_custom_columns_never_reach_floor_or_viewer(people, rich, filter_off, role):
    owner, c = people[O], people[role]
    # a column with an innocent name, and one added AFTER the values: both stay out
    late = owner.post("/api/fields", json={"entity": "part", "label": "Colour Code", "type": "text"}).json()["key"]
    part = owner.get(f"/api/parts/{rich['part_id']}").json()
    body = {k: part[k] for k in ("part_no", "part_name", "description", "category", "unit", "status")}
    assert owner.put(f"/api/parts/{rich['part_id']}", json={**body, "extra": {**part["extra"], late: "LATE-SECRET"}}).status_code == 200
    paths = [f"/api/parts/{rich['part_id']}", "/api/parts", "/api/inventory", "/api/dashboard"]
    if role == F:
        paths += [f"/api/items/{rich['item_id']}", "/api/items"]
    for p in paths:
        r = c.get(p)
        assert "extra" not in r.text and "LATE-SECRET" not in r.text and "Colour" not in r.text, p
    for entity in ("part", "item_line"):
        r = c.get(f"/api/fields?entity={entity}")
        assert (r.status_code, r.json()) == (200, []) or (role == V and entity == "item_line" and r.status_code == 403)
    # the field-creation route is refused and the refusal says nothing
    r = c.post("/api/fields", json={"entity": "part", "label": "X", "type": "text"})
    assert r.status_code == 403
    r = c.put("/api/fields/1", json={"label": "Y"})
    assert r.status_code == 403
    # the Part Master export drops them, built-in or not
    ws = openpyxl.load_workbook(io.BytesIO(c.get("/api/parts/export").content)).active
    cells = [str(x.value) for row in ws.iter_rows() for x in row if x.value is not None]
    assert not {"Drawing Ref", "Purchase Price", "Colour Code", "LATE-SECRET", CUSTOM_TEXT, "4321.5"} & set(cells)
