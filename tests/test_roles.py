"""The four roles, enforced on the server (Phase 1, task 2).

Who may do what is written out below in EXPECTED, one line per route: it must match the code,
and every role is tried against every route over HTTP. Floor and Viewer must never receive a
rate, a cost, a value, a sale or a customer, from any route.
"""
import io
import json
import math
import re

import openpyxl
import pytest
from fastapi.routing import APIRoute

from app.main import app
from app.permissions import HIDDEN_KEYS

from conftest import add_user, client_as

O, A, F, V = "owner", "accounts", "floor", "viewer"
ALL = {O, A, F, V}

# (method, path) -> roles allowed. Written from CLAUDE.md and Aadish's answers (docs/DECISIONS.md, 3 Oct 2026).
EXPECTED = {
    ("GET", "/api/meta"): ALL,
    ("GET", "/api/dashboard"): ALL,
    ("GET", "/api/fields"): ALL,
    ("POST", "/api/fields"): {O},
    ("PUT", "/api/fields/{field_id}"): {O},
    # Part Master: everyone reads (money hidden); Owner and Accounts change it
    ("GET", "/api/parts"): ALL,
    ("GET", "/api/parts/export"): ALL,
    ("GET", "/api/parts/{part_id}"): ALL,
    ("POST", "/api/parts"): {O, A},
    ("POST", "/api/parts/import"): {O, A},
    ("PUT", "/api/parts/{part_id}"): {O, A},
    ("POST", "/api/parts/{part_id}/status"): {O, A},
    ("DELETE", "/api/parts/{part_id}"): {O, A},
    # Parties (customers): never Floor or Viewer
    ("GET", "/api/parties"): {O, A},
    ("GET", "/api/parties/export"): {O, A},
    ("GET", "/api/parties/{party_id}"): {O, A},
    ("POST", "/api/parties"): {O, A},
    ("POST", "/api/parties/import"): {O, A},
    ("PUT", "/api/parties/{party_id}"): {O, A},
    ("POST", "/api/parties/{party_id}/status"): {O, A},
    ("DELETE", "/api/parties/{party_id}"): {O, A},
    # Item Master Data: Floor reads (for production, without rates); Owner and Accounts change it
    ("GET", "/api/items"): {O, A, F},
    ("GET", "/api/items/{item_id}"): {O, A, F},
    ("GET", "/api/items/{item_id}/export"): {O, A},
    ("POST", "/api/items"): {O, A},
    ("PUT", "/api/items/{item_id}"): {O, A},
    ("DELETE", "/api/items/{item_id}"): {O, A},
    ("POST", "/api/items/{item_id}/lines"): {O, A},
    ("PUT", "/api/items/{item_id}/lines/{line_id}"): {O, A},
    ("POST", "/api/items/{item_id}/lines/{line_id}/status"): {O, A},
    ("DELETE", "/api/items/{item_id}/lines/{line_id}"): {O, A},
    ("POST", "/api/items/{item_id}/import"): {O, A},
    # Inventory
    ("GET", "/api/inventory"): ALL,
    ("GET", "/api/inventory/transactions"): ALL,
    ("GET", "/api/inventory/export"): ALL,
    ("POST", "/api/inventory/receipt"): {O, A, F},
    ("POST", "/api/inventory/adjust"): {O, F},
    ("POST", "/api/inventory/import"): {O, F},
    ("PUT", "/api/inventory/{part_id}/settings"): {O, A},
    # Production and sets
    ("POST", "/api/production/check"): {O, F},
    ("POST", "/api/production"): {O, F},
    ("GET", "/api/production"): {O, A, F},
    ("GET", "/api/production/{order_id}"): {O, A, F},
    ("GET", "/api/sets"): {O, A, F},
    ("GET", "/api/sets/{set_id}"): {O, A, F},
    ("POST", "/api/sets"): {O, A},
    ("PUT", "/api/sets/{set_id}"): {O, A},
    ("POST", "/api/sets/{set_id}/status"): {O, A},
    ("DELETE", "/api/sets/{set_id}"): {O, A},
    ("POST", "/api/sets/{set_id}/check"): {O, F},
    ("POST", "/api/sets/{set_id}/record"): {O, F},
    # Sales
    ("GET", "/api/sales"): {O, A},
    ("GET", "/api/sales/{sale_id}"): {O, A},
    ("POST", "/api/sales"): {O, A},
    # Suggested low and critical levels: the owner's, like the levels themselves (Aadish, 6 Oct 2026)
    ("GET", "/api/reorder"): {O},
    ("PUT", "/api/reorder/settings"): {O},
    ("POST", "/api/reorder/apply"): {O},
    # Audit trail
    ("GET", "/api/audit"): {O},
    # Users
    ("GET", "/api/users"): {O},
    ("POST", "/api/users"): {O},
    ("PUT", "/api/users/{user_id}"): {O},
    ("POST", "/api/users/{user_id}/password"): {O},
}
# Open to every logged-in person, or to nobody logged in: not role rules.
NOT_ROLE_RULED = {"/api/health", "/api/auth/login", "/api/auth/logout", "/api/auth/me", "/api/auth/password"}


def _all_routes(routes):
    """FastAPI keeps included routers nested (fastapi.routing._IncludedRouter): walk into them."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from _all_routes(route.original_router.routes)
        elif hasattr(route, "routes"):
            yield from _all_routes(route.routes)


def api_routes():
    for route in _all_routes(app.routes):
        if route.path.startswith("/api/") and route.path not in NOT_ROLE_RULED:
            for method in route.methods:
                yield method, route


def test_the_route_walk_finds_the_whole_api():
    paths = {route.path for route in _all_routes(app.routes)}
    assert {"/api/parts", "/api/sales/{sale_id}", "/api/users", "/api/auth/login"} <= paths
    assert len([1 for _ in api_routes()]) == len(EXPECTED)


def route_roles(route):
    found = [getattr(dep.call, "roles", None) for dep in route.dependant.dependencies]
    found = [r for r in found if r is not None]
    return set(found[0]) if len(found) == 1 else None


@pytest.fixture
def people(client):
    """The owner's browser plus one logged-in browser for each other role."""
    for role in (A, F, V):
        add_user(role, role)
    return {O: client, A: client_as(A), F: client_as(F), V: client_as(V)}


def test_every_api_route_has_exactly_one_role_rule_and_it_is_the_expected_one():
    seen = set()
    for method, route in api_routes():
        roles = route_roles(route)
        assert roles is not None, f"{method} {route.path} has no role rule (or more than one)"
        assert (method, route.path) in EXPECTED, f"{method} {route.path} is missing from EXPECTED in this test"
        assert roles == EXPECTED[(method, route.path)], f"{method} {route.path}: code allows {roles}"
        seen.add((method, route.path))
    assert seen == set(EXPECTED), f"routes in EXPECTED that no longer exist: {set(EXPECTED) - seen}"


def test_every_role_against_every_route(people):
    """Refused roles get 403 before anything else happens; allowed roles never get 403.
    Ids that don't exist and empty bodies are used, so nothing real is changed."""
    for method, route in api_routes():
        path = re.sub(r"\{[a-z_]+\}", "999999", route.path)
        query = "?entity=part" if route.path == "/api/fields" else ""
        for role, c in people.items():
            r = c.request(method, path + query, json={} if method in {"POST", "PUT"} else None)
            allowed = role in EXPECTED[(method, route.path)]
            if allowed:
                assert r.status_code != 403, f"{role} refused at {method} {route.path}: {r.text}"
            else:
                assert r.status_code == 403, f"{role} got {r.status_code} at {method} {route.path}"
                assert "detail" in r.json()


def _walk_numbers(data):
    """Every number in an answer (not digits inside text: a timestamp like ...:37.512 is not a rate of 37.5)."""
    if isinstance(data, dict):
        for v in data.values():
            yield from _walk_numbers(v)
    elif isinstance(data, list):
        for x in data:
            yield from _walk_numbers(x)
    elif isinstance(data, (int, float)) and not isinstance(data, bool):
        yield data


SECRET_TEXT = ("Secret Customer", "CUST-SECRET", "PO-SECRET", "SAL-0000")
SECRET_NUMBERS = (25382, 37.5)  # the sale's rate and the stock-in rate used by busy_factory


def _walk_keys(data):
    if isinstance(data, dict):
        for k, v in data.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(data, list):
        for x in data:
            yield from _walk_keys(x)


@pytest.fixture
def busy_factory(people):
    """Real data with money and a customer in it: stock in with a rate, production, a set, a sale."""
    owner = people[O]
    items = owner.get("/api/items").json()
    lh = items[0]
    lines = owner.get(f"/api/items/{lh['id']}").json()["lines"]
    for line in lines:
        assert owner.post("/api/inventory/receipt", json={
            "part_id": line["part_id"], "qty": line["qty"] * 4, "rate": 37.5, "reference": "INV-77"}).status_code == 201
    order = owner.post("/api/production", json={"item_id": lh["id"], "qty": 2}).json()
    party = owner.post("/api/parties", json={"party_code": "CUST-SECRET", "party_name": "Secret Customer Pvt Ltd",
                                              "party_type": "Customer"}).json()
    sale = owner.post("/api/sales", json={"party_id": party["id"], "part_id": lh["part_id"], "qty": 1, "rate": 25382,
                                          "reference": "PO-SECRET"})
    assert sale.status_code == 201, sale.text
    t2 = next(s for s in owner.get("/api/sets").json() if s["code"] == "T2-SET")
    return {"part_id": lines[0]["part_id"], "item_id": lh["id"], "order_id": order["id"], "set_id": t2["id"],
            "line_id": lines[0]["id"], "party": party}


@pytest.mark.parametrize("role", [F, V])
def test_floor_and_viewer_never_receive_money_sales_or_customers(people, busy_factory, role):
    c = people[role]
    ids = {k: busy_factory[k] for k in ("part_id", "item_id", "order_id", "set_id")}
    checked = 0
    for method, route in api_routes():
        if method != "GET" or role not in EXPECTED[(method, route.path)] or route.path.endswith("/export"):
            continue
        path = route.path.format(**{k: ids.get(k, 1) for k in re.findall(r"\{([a-z_]+)\}", route.path)})
        r = c.get(path + ("?entity=part" if route.path == "/api/fields" else ""))
        assert r.status_code == 200, f"{role} {path}: {r.status_code} {r.text}"
        leaked = set(_walk_keys(r.json())) & HIDDEN_KEYS
        assert not leaked, f"{role} got {leaked} from {path}"
        for secret in SECRET_TEXT:
            assert secret not in r.text, f"{role} saw '{secret}' in {path}"
        assert not set(_walk_numbers(r.json())) & set(SECRET_NUMBERS), f"{role} saw a rate or sale amount in {path}"
        checked += 1
    assert checked >= 7 if role == F else checked >= 5
    # answers to changes are filtered too
    if role == F:
        r = c.post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 1, "reference": "GRN-5"})
        assert r.status_code == 201 and not set(_walk_keys(r.json())) & HIDDEN_KEYS
        r = c.post("/api/production/check", json={"item_id": busy_factory["item_id"], "qty": 1})
        assert r.status_code == 200 and not set(_walk_keys(r.json())) & HIDDEN_KEYS


def test_the_sale_shows_as_a_dispatch_for_floor(people, busy_factory):
    """Aadish, 3 Oct 2026: stock going out to a customer shows as "Dispatch", without customer or sale number."""
    moves = people[F].get("/api/inventory/transactions").json()
    assert not [m for m in moves if m["type"] == "SALE"]
    dispatches = [m for m in moves if m["type"] == "DISPATCH"]
    assert dispatches and all(m["type_label"] == "Dispatch" and m["note"] == "" and m["reference"] == ""
                              and m["ref_id"] is None and m["qty"] < 0 for m in dispatches)


def test_owner_and_accounts_still_see_money(people, busy_factory):
    for role in (O, A):
        inv = people[role].get("/api/inventory").json()
        assert any(r["rate"] == 37.5 and r["value"] > 0 for r in inv)
        assert people[role].get("/api/dashboard").json()["kpis"]["total_sales"] == 25382.0
        assert any(m["note"].startswith("Secret Customer") for m in people[role].get("/api/inventory/transactions").json())


@pytest.mark.parametrize("role", [F, V])
def test_inventory_export_has_no_money_columns_for_floor_and_viewer(people, busy_factory, role):
    r = people[role].get("/api/inventory/export")
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert "Rate" not in cells and "Value" not in cells and "Total stock value" not in cells
    assert "On Hand" in cells and "37.5" not in cells


def test_owner_export_keeps_money_columns(people, busy_factory):
    ws = openpyxl.load_workbook(io.BytesIO(people[O].get("/api/inventory/export").content)).active
    header = [c.value for c in next(ws.iter_rows())]
    assert "Rate" in header or any("Rate" == c.value for row in ws.iter_rows(max_row=3) for c in row)


# ---------- rules inside a route ----------

def test_floor_stock_in_without_a_rate_only(people, busy_factory):
    f = people[F]
    refused = f.post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 5, "rate": 10})
    assert refused.status_code == 403 and "rate" in refused.json()["detail"].lower()
    ok = f.post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 5, "reference": "GRN-1"})
    assert ok.status_code == 201
    # the valuation rate the owner set is untouched
    inv = next(r for r in people[O].get("/api/inventory").json() if r["part_id"] == busy_factory["part_id"])
    assert inv["rate"] == 37.5


def test_accounts_stock_in_with_rate_but_no_count_corrections(people, busy_factory):
    a = people[A]
    assert a.post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 5, "rate": 40}).status_code == 201
    assert a.post("/api/inventory/adjust", json={"part_id": busy_factory["part_id"], "counted_qty": 1,
                                                 "reason": "count"}).status_code == 403


def test_floor_corrects_a_count(people, busy_factory):
    r = people[F].post("/api/inventory/adjust", json={"part_id": busy_factory["part_id"], "counted_qty": 3, "reason": "Weekly count"})
    assert r.status_code == 200 and r.json()["qty_on_hand"] == 3
    assert "rate" not in r.json()


def test_accounts_change_the_rate_but_not_the_levels(people, busy_factory):
    pid = busy_factory["part_id"]
    a = people[A]
    assert a.put(f"/api/inventory/{pid}/settings", json={"rate": 41}).status_code == 200
    current = next(r for r in a.get("/api/inventory").json() if r["part_id"] == pid)
    same = a.put(f"/api/inventory/{pid}/settings", json={"min_level": current["min_level"],
                                                          "critical_level": current["critical_level"], "rate": 42})
    assert same.status_code == 200  # unchanged levels sent back with the form are fine
    refused = a.put(f"/api/inventory/{pid}/settings", json={"min_level": 99, "rate": 43})
    assert refused.status_code == 403 and "owner" in refused.json()["detail"]
    assert people[O].put(f"/api/inventory/{pid}/settings", json={"min_level": 99}).status_code == 200


def _count_sheet(rows, header=("Part No.", "Counted Qty", "Rate", "Low Level", "Critical Level")):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(list(header))
    for row in rows:
        ws.append(list(row))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_floor_imports_counted_quantities_only(people, busy_factory):
    part_no = next(r for r in people[O].get("/api/inventory").json() if r["part_id"] == busy_factory["part_id"])["part_no"]
    f = people[F]
    with_rate = _count_sheet([(part_no, 7, 12.5, None, None)])
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", with_rate)})
    assert r.status_code == 200 and r.json()["error_count"] == 1
    assert "Floor imports counted quantities only" in r.json()["errors"][0]["message"]
    quantities = _count_sheet([(part_no, 7)], header=("Part No.", "Counted Qty"))
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", quantities)})
    assert r.status_code == 200 and r.json()["error_count"] == 0 and r.json()["adjusted"] == 1


def test_custom_columns_follow_the_list_they_belong_to(people):
    for role, entity, code in ((F, "party", 403), (V, "party", 403), (V, "item_line", 403), (F, "item_line", 200),
                               (A, "party", 200), (V, "part", 200)):
        assert people[role].get(f"/api/fields?entity={entity}").status_code == code, (role, entity)


def test_api_description_is_for_the_owner_only(people):
    assert people[O].get("/api/openapi.json").status_code == 200
    for role in (A, F, V):
        assert people[role].get("/api/openapi.json").status_code == 403
        assert people[role].get("/api/docs").status_code == 403


def test_a_role_change_applies_at_once(people):
    """The owner moves Accounts to Floor: the next request already gets Floor's answer."""
    a = people[A]
    assert a.get("/api/sales").status_code == 200
    uid = next(u["id"] for u in people[O].get("/api/users").json() if u["username"] == A)
    people[O].put(f"/api/users/{uid}", json={"full_name": "Accounts", "role": "floor", "is_active": True})
    assert a.get("/api/sales").status_code == 403
    assert "rate" not in json.dumps(a.get("/api/inventory").json())


# ---------- tester's additions: odd paths, refused writes, role changes ----------

def _no_money(role, where, response):
    leaked = set(_walk_keys(response.json())) & HIDDEN_KEYS
    assert not leaked, f"{role} got {leaked} from {where}"
    for secret in SECRET_TEXT:
        assert secret not in response.text, f"{role} saw '{secret}' in {where}"
    assert not set(_walk_numbers(response.json())) & set(SECRET_NUMBERS), f"{role} saw a rate or sale amount in {where}"


def _ledger(owner):
    return owner.get("/api/inventory/transactions?limit=1000").json()


def _stock(owner):
    return {r["part_id"]: (r["qty_on_hand"], r["min_level"], r["critical_level"], r["rate"])
            for r in owner.get("/api/inventory?include_inactive=true").json()}


def test_floor_stock_in_with_rate_zero_is_refused_but_an_empty_rate_is_fine(people, busy_factory):
    f, pid = people[F], busy_factory["part_id"]
    before = len(_ledger(people[O]))
    for rate in (0, 0.0, "0"):
        r = f.post("/api/inventory/receipt", json={"part_id": pid, "qty": 2, "rate": rate})
        assert r.status_code == 403, (rate, r.status_code, r.text)
    assert len(_ledger(people[O])) == before  # nothing posted
    r = f.post("/api/inventory/receipt", json={"part_id": pid, "qty": 2, "rate": None, "reference": "GRN-9"})
    assert r.status_code == 201, r.text
    _no_money(F, "receipt answer", r)
    inv = next(x for x in people[O].get("/api/inventory").json() if x["part_id"] == pid)
    assert inv["rate"] == 37.5  # Floor's receipt never touches the valuation rate
    move = _ledger(people[O])[0]
    assert move["type"] == "RECEIPT" and move["rate"] is None and move["reference"] == "GRN-9"


def test_accounts_cannot_use_the_stock_count_import(people, busy_factory):
    """Accounts may not correct counts or set levels, so the count import (STOCK_COUNT) is refused outright,
    even as a dry run, and nothing changes."""
    owner = people[O]
    part_no = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == busy_factory["part_id"])["part_no"]
    before, ledger = _stock(owner), len(_ledger(owner))
    for sheet in (_count_sheet([(part_no, 999, 1, 50, 10)]),
                  _count_sheet([(part_no, None, None, 50, 10)]),
                  _count_sheet([(part_no, 999)], header=("Part No.", "Counted Qty"))):
        for dry in ("true", "false"):
            r = people[A].post(f"/api/inventory/import?dry_run={dry}", files={"file": ("count.xlsx", sheet)})
            assert r.status_code == 403, r.text
    assert _stock(owner) == before and len(_ledger(owner)) == ledger


def test_viewer_is_refused_every_write_even_with_a_valid_request(people, busy_factory):
    owner, v = people[O], people[V]
    pid, item_id, set_id = busy_factory["part_id"], busy_factory["item_id"], busy_factory["set_id"]
    part = owner.get(f"/api/parts/{pid}").json()
    part_body = {k: part[k] for k in ("part_no", "part_name", "description", "category", "unit", "status", "extra")}
    sheet = _count_sheet([(part["part_no"], 1)], header=("Part No.", "Counted Qty"))
    before, ledger = _stock(owner), len(_ledger(owner))
    parts_before = owner.get("/api/parts").json()
    attempts = [
        ("POST", "/api/inventory/receipt", {"part_id": pid, "qty": 5}),
        ("POST", "/api/inventory/adjust", {"part_id": pid, "counted_qty": 0, "reason": "count"}),
        ("PUT", f"/api/inventory/{pid}/settings", {"min_level": 1}),
        ("POST", "/api/production/check", {"item_id": item_id, "qty": 1}),
        ("POST", "/api/production", {"item_id": item_id, "qty": 1}),
        ("POST", f"/api/sets/{set_id}/check", {"count": 1}),
        ("POST", f"/api/sets/{set_id}/record", {"count": 1}),
        ("POST", "/api/sales", {"party_id": busy_factory["party"]["id"], "part_id": pid, "qty": 1, "rate": 1}),
        ("POST", "/api/parts", {**part_body, "part_no": "VIEWER-1"}),
        ("PUT", f"/api/parts/{pid}", {**part_body, "part_name": "renamed by viewer"}),
        ("POST", f"/api/parts/{pid}/status", {"status": "Inactive"}),
        ("DELETE", f"/api/parts/{pid}", None),
        ("POST", "/api/fields", {"entity": "part", "label": "Viewer column", "type": "text"}),
        ("POST", f"/api/sets/{set_id}/status", {"status": "Inactive"}),
        ("POST", "/api/users", {"username": "sneaky", "full_name": "S", "role": "owner", "password": "a-long-password-1"}),
    ]
    for method, path, body in attempts:
        r = v.request(method, path, json=body)
        assert r.status_code == 403, f"viewer {method} {path}: {r.status_code} {r.text}"
    for path in ("/api/inventory/import?dry_run=false", "/api/parts/import?dry_run=false"):
        assert v.post(path, files={"file": ("x.xlsx", sheet)}).status_code == 403
    assert _stock(owner) == before and len(_ledger(owner)) == ledger
    assert owner.get("/api/parts").json() == parts_before
    assert all(s["status"] == "Active" for s in owner.get("/api/sets").json() if s["id"] == set_id)


def test_insufficient_stock_answer_to_floor_has_no_money_and_uses_no_number(people, busy_factory):
    f, owner = people[F], people[O]
    last = owner.get("/api/production").json()[0]["number"]
    ledger = len(_ledger(owner))
    r = f.post("/api/production", json={"item_id": busy_factory["item_id"], "qty": 100000})
    assert r.status_code == 409 and r.json()["detail"] == "Insufficient Stock"
    assert r.json()["shortages"] and all("short_by" in s for s in r.json()["shortages"])
    _no_money(F, "409 production", r)
    r = f.post(f"/api/sets/{busy_factory['set_id']}/record", json={"count": 100000})
    assert r.status_code == 409 and r.json()["detail"] == "Insufficient Stock"
    _no_money(F, "409 set record", r)
    assert len(_ledger(owner)) == ledger
    # the next real production takes the very next number
    ok = f.post("/api/production", json={"item_id": busy_factory["item_id"], "qty": 1})
    assert ok.status_code == 201, ok.text
    _no_money(F, "production answer", ok)
    assert int(ok.json()["number"].split("-")[1]) == int(last.split("-")[1]) + 1


@pytest.mark.parametrize("role", [F, V])
def test_error_answers_carry_no_money(people, busy_factory, role):
    c = people[role]
    r = c.post("/api/inventory/receipt" if role == F else "/api/auth/password", json={"part_id": "x", "qty": -1})
    assert r.status_code == 422
    _no_money(role, "422", r)
    r = c.get("/api/parts/999999")
    assert r.status_code == 404
    _no_money(role, "404", r)


def test_set_check_and_record_answers_to_floor_have_no_money(people, busy_factory):
    f, owner, set_id = people[F], people[O], busy_factory["set_id"]
    r = f.post(f"/api/sets/{set_id}/check", json={"count": 1})
    assert r.status_code == 200, r.text
    _no_money(F, "set check", r)
    # give the set enough stock, then record it as Floor
    for row in r.json()["rows"]:
        owner.post("/api/inventory/receipt", json={"part_id": row["part_id"], "qty": row["required"] + 1, "rate": 37.5})
    r = f.post(f"/api/sets/{set_id}/record", json={"count": 1, "note": "shift A"})
    assert r.status_code == 201, r.text
    _no_money(F, "set record", r)
    for order in owner.get("/api/production").json()[:2]:
        _no_money(F, "production detail", f.get(f"/api/production/{order['id']}"))


@pytest.mark.parametrize("role", [F, V])
def test_the_sold_item_part_hides_the_sale_from_floor_and_viewer(people, busy_factory, role):
    """The crawl above opens a component; the item that was actually sold (LH) carries the SALE movement."""
    owner = people[O]
    lh_part = next(i for i in owner.get("/api/items").json() if i["id"] == busy_factory["item_id"])["part_id"]
    for path in (f"/api/parts/{lh_part}", f"/api/inventory/transactions?part_id={lh_part}", "/api/dashboard",
                 "/api/inventory/transactions?limit=1000", "/api/parts", "/api/inventory?include_inactive=true"):
        r = people[role].get(path)
        assert r.status_code == 200
        _no_money(role, path, r)
    # Aadish: for Floor and Viewer a sale's movement shows as a "Dispatch" without note, reference or sale id
    for path in (f"/api/parts/{lh_part}", "/api/dashboard"):
        body = people[role].get(path).json()
        moves = body["transactions"] if "transactions" in body else body["recent_transactions"]
        assert not [m for m in moves if m["type"] == "SALE"], f"{role} sees a SALE movement in {path}"
        out = [m for m in moves if m["type"] == "DISPATCH"]
        assert out and out[0]["qty"] == -1 and out[0]["reference"] == "", (path, out)
        assert out[0].get("note", "") == "" and out[0].get("ref_id") is None
        assert out[0].get("type_label", "Dispatch") == "Dispatch"
    ledger = people[role].get(f"/api/inventory/transactions?part_id={lh_part}").json()
    out = [m for m in ledger if m["type"] == "DISPATCH"]
    assert out and all(m["ref_type"] == "DISPATCH" and m["ref_id"] is None and m["note"] == "" for m in out)
    assert not any("SAL" in str(m) for m in ledger)
    # the owner still sees who bought it
    owner_moves = owner.get(f"/api/parts/{lh_part}").json()["transactions"]
    assert any(m["note"].startswith("Secret Customer") for m in owner_moves)


@pytest.mark.parametrize("role", [F, V])
def test_dashboard_version_does_not_count_sales_for_floor_and_viewer(people, busy_factory, role):
    """sales_count is hidden from Floor and Viewer, but 'version' is '<last stock movement id>-<last sale id>',
    and a sale id is the count of sales. Make two more sales and the number follows them."""
    owner = people[O]
    lh_part = next(i for i in owner.get("/api/items").json() if i["id"] == busy_factory["item_id"])["part_id"]
    owner.post("/api/production", json={"item_id": busy_factory["item_id"], "qty": 2})
    for _ in range(2):
        assert owner.post("/api/sales", json={"party_id": busy_factory["party"]["id"], "part_id": lh_part,
                                              "qty": 1, "rate": 10}).status_code == 201
    sales_count = owner.get("/api/dashboard").json()["kpis"]["sales_count"]
    assert sales_count == 3
    version = people[role].get("/api/dashboard").json()["version"]
    assert not version.endswith(f"-{sales_count}"), f"{role} can read the number of sales from version={version!r}"


def _add_custom_column(owner, entity, label, field_type="number"):
    r = owner.post("/api/fields", json={"entity": entity, "label": label, "type": field_type})
    assert r.status_code == 201, r.text
    return r.json()["key"]


def _set_part_extra(owner, pid, extra):
    part = owner.get(f"/api/parts/{pid}").json()
    body = {k: part[k] for k in ("part_no", "part_name", "description", "category", "unit", "status")}
    r = owner.put(f"/api/parts/{pid}", json={**body, "extra": extra})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("role", [F, V])
def test_part_export_drops_a_custom_column_the_json_answer_hides(people, busy_factory, role):
    """A Part Master column called 'Rate' gets the key 'rate', which every JSON answer to Floor and Viewer
    drops. The Part Master Excel export must not hand them the same figure."""
    owner = people[O]
    key = _add_custom_column(owner, "part", "Rate")
    _set_part_extra(owner, busy_factory["part_id"], {key: 4321.5})
    assert "4321.5" not in people[role].get(f"/api/parts/{busy_factory['part_id']}").text  # JSON: hidden
    r = people[role].get("/api/parts/export")
    assert r.status_code == 200
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    cells = [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]
    assert "Rate" not in cells and "4321.5" not in cells, f"{role} gets the Rate column in the Part Master export"


@pytest.mark.parametrize("role", [F, V])
def test_custom_columns_never_reach_floor_and_viewer(people, busy_factory, role):
    """Any custom column may hold a price ('Purchase Price', 'Vendor Price'), so Floor and Viewer get none:
    not in parts, items or the Part Master export, and /api/fields lists none for them."""
    owner = people[O]
    key = _add_custom_column(owner, "part", "Purchase Price")
    text_key = _add_custom_column(owner, "part", "Drawing Ref", "text")
    _set_part_extra(owner, busy_factory["part_id"], {key: 4321.5, text_key: "DRG-SECRET"})
    line_key = _add_custom_column(owner, "item_line", "Vendor Price")
    item = owner.get(f"/api/items/{busy_factory['item_id']}").json()
    line = item["lines"][0]
    body = {k: line[k] for k in ("sr_no", "part_id", "component_name", "material", "qty", "rate", "remark")}
    r = owner.put(f"/api/items/{item['id']}/lines/{line['id']}", json={**body, "extra": {line_key: 8765.25}})
    assert r.status_code == 200, r.text
    assert "4321.5" in owner.get(f"/api/parts/{busy_factory['part_id']}").text  # the owner still has them
    c = people[role]
    paths = [f"/api/parts/{busy_factory['part_id']}", "/api/parts"]
    if role == F:
        paths += [f"/api/items/{item['id']}", "/api/items"]
    for path in paths:
        r = c.get(path)
        assert r.status_code == 200
        assert "extra" not in set(_walk_keys(r.json())), f"{role} got custom columns from {path}"
        for secret in ("4321.5", "8765.25", "DRG-SECRET"):
            assert secret not in r.text, f"{role} saw {secret} in {path}"
    for entity in ("part",) + (("item_line",) if role == F else ()):
        r = c.get(f"/api/fields?entity={entity}")
        assert r.status_code == 200 and r.json() == [], (entity, r.text)
    ws = openpyxl.load_workbook(io.BytesIO(c.get("/api/parts/export").content)).active
    cells = [str(x.value) for row in ws.iter_rows() for x in row if x.value is not None]
    assert not {"Purchase Price", "Drawing Ref", "4321.5", "DRG-SECRET"} & set(cells)
    owner_cells = [str(x.value) for row in openpyxl.load_workbook(
        io.BytesIO(owner.get("/api/parts/export").content)).active.iter_rows() for x in row]
    assert "Purchase Price" in owner_cells and "4321.5" in owner_cells


@pytest.mark.parametrize("role", [F, V])
def test_other_downloads_are_refused_to_floor_and_viewer(people, busy_factory, role):
    """Fail closed: only the inventory and Part Master exports are downloads for Floor and Viewer."""
    c = people[role]
    assert c.get("/api/inventory/export").status_code == 200
    assert c.get("/api/parts/export").status_code == 200
    for path in (f"/api/items/{busy_factory['item_id']}/export", "/api/parties/export"):
        assert c.get(path).status_code == 403, path


def test_floor_import_answer_has_no_money_and_a_rate_column_changes_nothing(people, busy_factory):
    owner, f = people[O], people[F]
    part_no = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == busy_factory["part_id"])["part_no"]
    before, ledger = _stock(owner), len(_ledger(owner))
    stored = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == busy_factory["part_id"])
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", _count_sheet([(part_no, 7, 0, None, None)]))})
    assert r.status_code == 200 and r.json()["error_count"] == 1, r.text  # any rate: refused, nothing saved
    _no_money(F, "import answer", r)
    # Level columns that differ (a sheet exported before the owner changed levels) are left as they are and
    # counted in the answer, instead of refusing the row (reviewer, 6 Oct 2026). Floor still can't change levels.
    for sheet in (_count_sheet([(part_no, None, None, stored["min_level"] + 5, None)]),
                  _count_sheet([(part_no, None, None, None, stored["critical_level"] + 1)])):
        r = f.post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", sheet)})
        assert r.status_code == 200 and r.json()["error_count"] == 0 and r.json()["levels_ignored"] == 1, r.text
        assert r.json()["settings_updated"] == 0
        _no_money(F, "import answer", r)
    assert _stock(owner) == before and len(_ledger(owner)) == ledger
    # an empty Rate column in Floor's sheet is fine
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("count.xlsx", _count_sheet([(part_no, 7, None, None, None)]))})
    assert r.status_code == 200 and r.json()["error_count"] == 0 and r.json()["adjusted"] == 1, r.text
    assert _stock(owner)[busy_factory["part_id"]][3] == 37.5


def test_role_changes_mid_session_both_ways(people, busy_factory):
    owner, f = people[O], people[F]
    users = {u["username"]: u["id"] for u in owner.get("/api/users").json()}
    # Floor promoted to Accounts: rates appear on the very next request, sales open up
    assert "rate" not in f.get("/api/inventory").json()[0]
    owner.put(f"/api/users/{users[F]}", json={"full_name": "Floor", "role": "accounts", "is_active": True})
    assert "rate" in f.get("/api/inventory").json()[0]
    assert f.get("/api/sales").status_code == 200
    assert f.post("/api/inventory/adjust", json={"part_id": busy_factory["part_id"], "counted_qty": 1,
                                                 "reason": "x"}).status_code == 403
    # Accounts demoted to Viewer: an open Stock In form is refused, nothing posted
    ledger = len(_ledger(owner))
    owner.put(f"/api/users/{users[A]}", json={"full_name": "Accounts", "role": "viewer", "is_active": True})
    assert people[A].post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 1, "rate": 5}).status_code == 403
    assert len(_ledger(owner)) == ledger
    assert "rate" not in people[A].get("/api/inventory").json()[0]
    # switched off: logged out at once
    owner.put(f"/api/users/{users[V]}", json={"full_name": "Viewer", "role": "viewer", "is_active": False})
    assert people[V].get("/api/dashboard").status_code == 401


def test_a_second_owner_demoted_loses_owner_routes_at_once(people):
    owner = people[O]
    add_user("owner2", "owner")
    o2 = client_as("owner2")
    assert o2.get("/api/users").status_code == 200
    uid = next(u["id"] for u in owner.get("/api/users").json() if u["username"] == "owner2")
    assert owner.put(f"/api/users/{uid}", json={"full_name": "Owner2", "role": "floor", "is_active": True}).status_code == 200
    assert o2.get("/api/users").status_code == 403
    assert o2.get("/api/openapi.json").status_code == 403
    assert o2.post("/api/fields", json={"entity": "part", "label": "X", "type": "text"}).status_code == 403


def test_floor_count_round_trip_export_fill_on_hand_import(people, busy_factory):
    """Floor exports the inventory sheet, writes the counted figures in 'On Hand' and imports it back.
    The levels in the sheet are the stored ones, so they are ignored; only quantities change."""
    owner, f = people[O], people[F]
    pid = busy_factory["part_id"]
    owner.put(f"/api/inventory/{pid}/settings", json={"min_level": 6, "critical_level": 2})
    before = _stock(owner)
    wb = openpyxl.load_workbook(io.BytesIO(f.get("/api/inventory/export").content))
    ws = wb.active
    rows = list(ws.iter_rows())
    head_idx = next(i for i, row in enumerate(rows) if any(c.value == "Part No." for c in row))
    header = [c.value for c in rows[head_idx]]
    assert "Rate" not in header and "Value" not in header
    col_no, col_qty = header.index("Part No."), header.index("On Hand")
    part_no = next(r for r in owner.get("/api/inventory").json() if r["part_id"] == pid)["part_no"]
    target = next(row for row in rows[head_idx + 1:] if row[col_no].value == part_no)
    target[col_qty].value = 3
    buf = io.BytesIO()
    wb.save(buf)
    r = f.post("/api/inventory/import?dry_run=true", files={"file": ("inventory.xlsx", buf.getvalue())})
    assert r.status_code == 200 and r.json()["error_count"] == 0, r.text
    assert _stock(owner) == before  # a dry run changes nothing
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("inventory.xlsx", buf.getvalue())})
    assert r.status_code == 200 and r.json()["error_count"] == 0, r.text
    assert r.json()["adjusted"] == 1 and r.json()["settings_updated"] == 0
    _no_money(F, "import answer", r)
    after = _stock(owner)
    assert after[pid] == (3, 6, 2, 37.5)
    assert {k: v for k, v in after.items() if k != pid} == {k: v for k, v in before.items() if k != pid}
    move = _ledger(owner)[0]
    assert move["type"] == "ADJUSTMENT" and move["part_id"] == pid and move["balance_after"] == 3


def test_floor_cannot_reimport_the_owners_export_with_rates(people, busy_factory):
    owner, f = people[O], people[F]
    before, ledger = _stock(owner), len(_ledger(owner))
    content = owner.get("/api/inventory/export").content
    r = f.post("/api/inventory/import?dry_run=false", files={"file": ("inventory.xlsx", content)})
    assert r.status_code == 200 and r.json()["error_count"] >= 1, r.text
    assert any("Rate" in e["message"] for e in r.json()["errors"])
    assert _stock(owner) == before and len(_ledger(owner)) == ledger


def test_accounts_rate_save_never_rewrites_the_levels(people, busy_factory):
    """Accounts sends the levels back unchanged with the rate; they are not written, so a level the owner
    changed in between stays."""
    owner, a, pid = people[O], people[A], busy_factory["part_id"]
    seen = next(r for r in a.get("/api/inventory").json() if r["part_id"] == pid)
    assert owner.put(f"/api/inventory/{pid}/settings", json={"min_level": 9, "critical_level": 4}).status_code == 200
    # Accounts' stale form: the old levels now differ from the stored ones, so it is refused
    r = a.put(f"/api/inventory/{pid}/settings", json={"min_level": seen["min_level"], "critical_level": seen["critical_level"], "rate": 50})
    assert r.status_code == 403
    r = a.put(f"/api/inventory/{pid}/settings", json={"min_level": 9, "critical_level": 4.00001, "rate": 50})
    assert r.status_code == 200, r.text
    assert _stock(owner)[pid][1:] == (9, 4, 50)
    assert a.put(f"/api/inventory/{pid}/settings", json={"critical_level": 0, "rate": 50}).status_code == 403


# ---------- level columns in the stock-count import; the monthly plan (reviewer's fixes, 6 Oct 2026) ----------

def _with_levels(owner, busy_factory, levels):
    """LH components (stocked by busy_factory) with these (low, critical) levels set by the owner:
    [(part_id, part_no)] in the same order."""
    lines = owner.get(f"/api/items/{busy_factory['item_id']}").json()["lines"][:len(levels)]
    for line, (low, critical) in zip(lines, levels):
        r = owner.put(f"/api/inventory/{line['part_id']}/settings", json={"min_level": low, "critical_level": critical})
        assert r.status_code == 200, r.text
    return [(line["part_id"], line["part_no"]) for line in lines]


def _import(c, sheet, dry_run):
    r = c.post(f"/api/inventory/import?dry_run={'true' if dry_run else 'false'}", files={"file": ("count.xlsx", sheet)})
    assert r.status_code == 200, r.text
    return r


def _counts(answer):
    return {k: answer[k] for k in ("error_count", "adjusted", "unchanged", "settings_updated", "levels_ignored",
                                   "levels_lowered")}


def test_floor_import_leaves_changed_levels_as_they_are_and_still_applies_the_counts(people, busy_factory):
    """A count sheet exported before the owner changed levels (e.g. with Suggested levels): Floor's import
    applies the counted quantities, leaves the level columns as they are, and says for how many parts
    (levels_ignored). No error, no setting changed, check first and real run alike."""
    owner, f = people[O], people[F]
    (p1, n1), (p2, n2), (p3, n3) = _with_levels(owner, busy_factory, [(10, 4), (8, 3), (6, 2)])
    before, ledger = _stock(owner), len(_ledger(owner))
    count1 = math.floor(before[p1][0]) + 1  # differs from what is on hand
    sheet = _count_sheet([
        (n1, count1, None, 15, 4),             # counted: applied; Low Level 15 instead of 10: left as it is
        (n2, None, None, 8, 1),                # nothing counted; Critical Level 1 instead of 3 (lower): left as it is
        (n3, before[p3][0], None, 6, 2),       # the stored levels: nothing to say; counted = on hand: unchanged
    ])
    expected = {"error_count": 0, "adjusted": 1, "unchanged": 1, "settings_updated": 0, "levels_ignored": 2,
                "levels_lowered": 0}
    r = _import(f, sheet, dry_run=True)
    assert _counts(r.json()) == expected, r.json()
    _no_money(F, "import check", r)
    assert _stock(owner) == before and len(_ledger(owner)) == ledger  # a check saves nothing

    r = _import(f, sheet, dry_run=False)
    assert _counts(r.json()) == expected, r.json()
    _no_money(F, "import answer", r)
    after = _stock(owner)
    assert after[p1] == (count1,) + before[p1][1:]  # the count; levels and rate as they were
    assert {k: v for k, v in after.items() if k != p1} == {k: v for k, v in before.items() if k != p1}
    moves = _ledger(owner)
    assert len(moves) == ledger + 1
    assert (moves[0]["type"], moves[0]["part_id"], moves[0]["balance_after"]) == ("ADJUSTMENT", p1, count1)
    entry = next(e for e in owner.get("/api/audit", params={"limit": 50}).json()["entries"] if e["action"] == "stock.import")
    assert entry["username"] == F
    assert entry["details"]["levels_left_as_they_are"] == 2
    assert entry["details"]["settings_updated"] == 0 and entry["details"]["settings_changes"] == []


def test_floor_import_with_a_rate_in_any_row_saves_nothing(people, busy_factory):
    """Levels are left as they are, but a Rate is still refused, and the file is all or nothing:
    the good row's count is not applied either."""
    owner, f = people[O], people[F]
    (p1, n1), (p2, n2) = _with_levels(owner, busy_factory, [(10, 4), (8, 3)])
    before, ledger = _stock(owner), len(_ledger(owner))
    sheet = _count_sheet([
        (n1, math.floor(before[p1][0]) + 1, None, 15, None),   # fine on its own (level left as it is)
        (n2, math.floor(before[p2][0]) + 1, 12.5, None, None),  # a rate: refused
    ])
    for dry_run in (True, False):
        r = _import(f, sheet, dry_run)
        assert r.json()["error_count"] == 1 and r.json()["errors"][0]["row"] == 3, r.json()
        assert r.json()["errors"][0]["message"] == f"{n2}: leave Rate empty. Floor imports counted quantities only"
        assert r.json()["settings_updated"] == 0
        _no_money(F, "import answer", r)
    assert _stock(owner) == before and len(_ledger(owner)) == ledger


def test_owner_import_counts_parts_whose_levels_the_file_would_lower_and_still_applies_them(people, busy_factory):
    """Usually an old file. The check step and the import say how many parts would get a lower low or critical
    level (levels_lowered, one per part); raising a level or keeping it doesn't count. The levels are applied."""
    owner = people[O]
    stored = [(10, 4), (8, 3), (6, 2), (5, 1), (0, 0), (9, 5)]
    in_file = [(9, 4),   # Low lower: counts
               (8, 2),   # Critical lower: counts
               (7, 3),   # both higher: doesn't count
               (5, 1),   # as stored: doesn't count, no change
               (2, 1),   # from nothing: higher, doesn't count
               (1, 0)]   # both lower: counts once
    parts = _with_levels(owner, busy_factory, stored)
    sheet = _count_sheet([(no, None, None, low, critical) for (_, no), (low, critical) in zip(parts, in_file)])
    before, ledger = _stock(owner), len(_ledger(owner))
    expected = {"error_count": 0, "adjusted": 0, "unchanged": 0, "settings_updated": 5, "levels_ignored": 0,
                "levels_lowered": 3}
    assert _counts(_import(owner, sheet, dry_run=True).json()) == expected
    assert _stock(owner) == before
    assert _counts(_import(owner, sheet, dry_run=False).json()) == expected
    after = _stock(owner)
    for (pid, no), (low, critical) in zip(parts, in_file):
        assert after[pid] == (before[pid][0], low, critical, before[pid][3]), no  # quantity and rate as they were
    assert len(_ledger(owner)) == ledger  # levels are not stock movements
    entry = next(e for e in owner.get("/api/audit", params={"limit": 50}).json()["entries"] if e["action"] == "stock.import")
    assert entry["username"] == O and len(entry["details"]["settings_changes"]) == 5

    # a file that only raises levels (or keeps them) warns about nothing
    (_, n1), (_, n2) = parts[:2]
    raise_only = _count_sheet([(n1, None, None, 20, 10), (n2, None, None, 8, 2)])
    for dry_run in (True, False):
        answer = _import(owner, raise_only, dry_run).json()
        assert (answer["error_count"], answer["levels_lowered"], answer["levels_ignored"]) == (0, 0, 0), answer
    assert _stock(owner)[parts[0][0]][1:3] == (20, 10)


def test_floor_never_receives_the_monthly_plan(people, busy_factory):
    """'Sets a month' is close to FML's volume: Floor gets it from no answer until Aadish decides
    (docs/OPEN_QUESTIONS.md, 6 Oct 2026). Every GET route Floor may use is tried. Owner and Accounts get it."""
    owner, f = people[O], people[F]
    set_id = busy_factory["set_id"]
    t2 = owner.get(f"/api/sets/{set_id}").json()
    body = {"code": t2["code"], "name": t2["name"], "notes": t2["notes"], "monthly_plan": 987.75,
            "lines": [{"item_id": line["item_id"], "qty": line["qty"]} for line in t2["lines"]]}
    r = owner.put(f"/api/sets/{set_id}", json=body)
    assert r.status_code == 200 and r.json()["monthly_plan"] == 987.75, r.text
    ids = {k: busy_factory[k] for k in ("part_id", "item_id", "order_id", "set_id")}
    checked = []
    for method, route in api_routes():
        if method != "GET" or F not in EXPECTED[(method, route.path)] or route.path.endswith("/export"):
            continue
        path = route.path.format(**{k: ids.get(k, 1) for k in re.findall(r"\{([a-z_]+)\}", route.path)})
        r = f.get(path + ("?entity=part" if route.path == "/api/fields" else ""))
        assert r.status_code == 200, f"floor {path}: {r.status_code} {r.text}"
        assert "monthly_plan" not in set(_walk_keys(r.json())), f"floor got monthly_plan from {path}"
        assert "987.75" not in r.text, f"floor saw the plan in {path}"
        checked.append(path)
    assert {"/api/sets", f"/api/sets/{set_id}"} <= set(checked) and len(checked) >= 8, checked
    r = f.post(f"/api/sets/{set_id}/check", json={"count": 1})
    assert r.status_code == 200 and "monthly_plan" not in set(_walk_keys(r.json())) and "987.75" not in r.text
    for role in (O, A):
        assert people[role].get(f"/api/sets/{set_id}").json()["monthly_plan"] == 987.75, role
        assert next(s for s in people[role].get("/api/sets").json() if s["id"] == set_id)["monthly_plan"] == 987.75
    assert people[V].get("/api/sets").status_code == 403
