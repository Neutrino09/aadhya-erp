"""The four roles, enforced on the server (Phase 1, task 2).

Who may do what is written out below in EXPECTED, one line per route: it must match the code,
and every role is tried against every route over HTTP. Floor and Viewer must never receive a
rate, a cost, a value, a sale or a customer, from any route.
"""
import io
import json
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
        for secret in ("Secret Customer", "CUST-SECRET", "PO-SECRET", "SAL-0000", "25382", "37.5"):
            assert secret not in r.text, f"{role} saw '{secret}' in {path}"
        checked += 1
    assert checked >= 7 if role == F else checked >= 5
    # answers to changes are filtered too
    if role == F:
        r = c.post("/api/inventory/receipt", json={"part_id": busy_factory["part_id"], "qty": 1, "reference": "GRN-5"})
        assert r.status_code == 201 and not set(_walk_keys(r.json())) & HIDDEN_KEYS
        r = c.post("/api/production/check", json={"item_id": busy_factory["item_id"], "qty": 1})
        assert r.status_code == 200 and not set(_walk_keys(r.json())) & HIDDEN_KEYS


def test_the_sale_still_shows_as_stock_going_out_for_floor(people, busy_factory):
    moves = people[F].get("/api/inventory/transactions").json()
    sale_moves = [m for m in moves if m["type"] == "SALE"]
    assert sale_moves and all(m["note"] == "" and m["reference"] == "" and m["qty"] < 0 for m in sale_moves)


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
