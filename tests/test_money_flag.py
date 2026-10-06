"""Answers for Floor and Viewer are BUILT without money, sales and customers, not only filtered afterwards
(docs/CURRENT_STATE.md, "must-do before the first Phase 3 route"; Aadish's rule for Floor, CLAUDE.md).

The filter in app/main.py (permissions.hide_money_and_customers) stays as a second layer. These tests switch it
off, so they see exactly what the routes build: a new money field (GST: taxable_value, cgst, igst, balance_due)
can't reach Floor or Viewer just because nobody added its name to the filter's list.
"""
import inspect
import re

import pytest
from sqlalchemy import event

from app import database, main, serializers
from app.permissions import HIDDEN_KEYS
from conftest import add_user, client_as  # noqa: F401
from test_roles import (  # noqa: F401
    A, EXPECTED, F, O, SECRET_NUMBERS, SECRET_TEXT, V, _walk_keys, _walk_numbers, api_routes, busy_factory, people,
)


def _get_paths(role, ids):
    for method, route in api_routes():
        if method != "GET" or role not in EXPECTED[(method, route.path)] or route.path.endswith("/export"):
            continue
        path = route.path.format(**{k: ids.get(k, 1) for k in re.findall(r"\{([a-z_]+)\}", route.path)})
        yield path + ("?entity=part" if route.path == "/api/fields" else "")


@pytest.fixture
def filter_off(monkeypatch):
    """The second layer switched off: what the routes themselves build."""
    def off():
        monkeypatch.setattr(main, "hide_money_and_customers", lambda data: data)
    return off


@pytest.mark.parametrize("role", [F, V])
def test_every_get_answer_is_built_without_money_and_equals_the_filtered_one(people, busy_factory, filter_off, role):
    c = people[role]
    ids = {k: busy_factory[k] for k in ("part_id", "item_id", "order_id", "set_id", "line_id")}
    paths = list(_get_paths(role, ids))
    assert len(paths) >= 5
    filtered = {p: c.get(p) for p in paths}
    filter_off()
    problems = []
    for p in paths:
        raw = c.get(p)
        assert raw.status_code == 200, (role, p, raw.status_code, raw.text)
        leaked = set(_walk_keys(raw.json())) & HIDDEN_KEYS
        if leaked:
            problems.append(f"{p}: money keys built into the answer: {sorted(leaked)}")
        for secret in SECRET_TEXT:
            if secret in raw.text:
                problems.append(f"{p}: '{secret}' built into the answer")
        if set(_walk_numbers(raw.json())) & set(SECRET_NUMBERS):
            problems.append(f"{p}: a rate or sale amount built into the answer")
        if raw.json() != filtered[p].json():
            problems.append(f"{p}: differs from what the filter lets through")
    assert not problems, "\n".join(problems)


def test_floor_answers_to_changes_are_built_without_money(people, busy_factory, filter_off):
    f = people[F]
    filter_off()
    pid, item = busy_factory["part_id"], busy_factory["item_id"]
    answers = {
        "receipt": f.post("/api/inventory/receipt", json={"part_id": pid, "qty": 1, "reference": "GRN-5"}),
        "adjust": f.post("/api/inventory/adjust", json={"part_id": pid, "counted_qty": 3, "reason": "count"}),
        "production check": f.post("/api/production/check", json={"item_id": item, "qty": 1}),
        "set check": f.post(f"/api/sets/{busy_factory['set_id']}/check", json={"count": 1}),
        "produce": f.post("/api/production", json={"item_id": item, "qty": 1}),
        "record set": f.post(f"/api/sets/{busy_factory['set_id']}/record", json={"count": 1}),
        "too much": f.post("/api/production", json={"item_id": item, "qty": 100000}),
    }
    for name, r in answers.items():
        assert r.status_code in (200, 201, 409), (name, r.status_code, r.text)
        assert not set(_walk_keys(r.json())) & HIDDEN_KEYS, f"{name}: money keys in the answer: {r.text[:300]}"
        for secret in SECRET_TEXT:
            assert secret not in r.text, f"{name}: '{secret}' in the answer"
        assert not set(_walk_numbers(r.json())) & set(SECRET_NUMBERS), f"{name}: a rate or sale amount in the answer"


@pytest.mark.parametrize("role", [F, V])
def test_the_dashboard_for_floor_and_viewer_never_asks_the_database_about_sales(people, busy_factory, role):
    statements = []

    def spy(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = database.state.engine
    event.listen(engine, "before_cursor_execute", spy)
    try:
        r = people[role].get("/api/dashboard")
        assert r.status_code == 200
        owner = people[O].get("/api/dashboard")
        assert owner.status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    # the statements of the Floor/Viewer request come first; the owner's (with sales) after it
    mine = []
    for s in statements:
        if "FROM users" in s or "user_sessions" in s:
            continue
        mine.append(s)
    first_owner = next((i for i, s in enumerate(mine) if re.search(r"\bsales\b", s)), None)
    assert first_owner is not None, "the owner's dashboard should read sales (test setup)"
    before = mine[:first_owner]
    assert before, "Floor/Viewer dashboard ran no statements?"
    assert not [s for s in before if re.search(r"\bsales\b", s)], "Floor/Viewer dashboard read the sales table"


def test_money_serializers_require_the_flag():
    """A serializer that can emit money has no default for `money`: a new caller has to decide."""
    for name in ("part_out", "inventory_row", "txn_out", "line_out", "item_out"):
        param = inspect.signature(getattr(serializers, name)).parameters.get("money")
        assert param is not None and param.default is inspect.Parameter.empty, name
