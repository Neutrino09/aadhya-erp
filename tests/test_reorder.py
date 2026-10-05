"""Suggested low and critical levels (services/reorder.py, migration 0007; Aadish, 6 Oct 2026).

Daily use = sets a month x the part's qty in one set / 30, over active sets with a plan.
Critical = ceil(daily use x delivery days); Low = ceil(daily use x (delivery days + safety days)).
"""
import io
import json
import math
import threading
from decimal import Decimal
from fractions import Fraction

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine, inspect, text

from app import database, migrate
from conftest import TEST_DATABASE_URL, add_user, client_as, log_in
from test_db_roles import two_logins  # noqa: F401  (the two-login fixture)

ON_POSTGRES = bool(TEST_DATABASE_URL)

# ---------- helpers ----------


def _parts(c):
    return {p["part_no"]: p for p in c.get("/api/parts").json()}


def _part(c, part_no):
    return _parts(c)[part_no]


def _t2(c):
    return next(s for s in c.get("/api/sets").json() if s["code"] == "T2-SET")


def _items(c):
    return {i["item_code"]: i for i in c.get("/api/items").json()}


def _set_body(s, **changes):
    body = {"code": s["code"], "name": s["name"], "notes": s["notes"],
            "lines": [{"item_id": line["item_id"], "qty": line["qty"]} for line in s["lines"]]}
    body.update(changes)
    return body


def _plan(c, s, plan):
    r = c.put(f"/api/sets/{s['id']}", json=_set_body(s, monthly_plan=plan))
    assert r.status_code == 200, r.text
    return r.json()


def _part_body(p, **changes):
    body = {k: p[k] for k in ("part_no", "part_name", "description", "category", "unit", "status")}
    body.update(changes)
    return body


def _lead(c, part_no, days, source=None):
    p = _part(c, part_no)
    changes = {"lead_days": days}
    if source is not None:
        changes["source"] = source
    r = c.put(f"/api/parts/{p['id']}", json=_part_body(p, **changes))
    assert r.status_code == 200, r.text
    return r.json()


def _rows(c):
    r = c.get("/api/reorder")
    assert r.status_code == 200, r.text
    return {row["part_no"]: row for row in r.json()["rows"]}


def _inventory(c):
    return {r["part_no"]: r for r in c.get("/api/inventory?include_inactive=true").json()}


def _audit(c, action):
    return [e for e in c.get("/api/audit", params={"limit": 500}).json()["entries"] if e["action"] == action]


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return {"file": ("parts.xlsx", out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


# ---------- 1. the worked example and rounding ----------

def test_no_plan_means_no_rows_and_safety_days_start_at_7(client):
    res = client.get("/api/reorder").json()
    assert res["safety_days"] == 7 and res["days_per_month"] == 30
    assert res["sets"] == [] and res["rows"] == []
    assert _t2(client)["monthly_plan"] == 0


def test_worked_example_t2_300_sets_al10001_30_days(client):
    t2 = _plan(client, _t2(client), 300)
    assert t2["monthly_plan"] == 300
    _lead(client, "AL10001", 30)
    res = client.get("/api/reorder").json()
    assert [(s["code"], s["monthly_plan"]) for s in res["sets"]] == [("T2-SET", 300)]
    row = {r["part_no"]: r for r in res["rows"]}["AL10001"]
    assert row["per_day"] == 20  # 300 x (1 LH + 1 RH) / 30
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (600, 740)
    assert row["differs"] is True and row["lead_days"] == 30

    r = client.put("/api/reorder/settings", json={"safety_days": 3})
    assert r.status_code == 200, r.text
    row = {x["part_no"]: x for x in r.json()["rows"]}["AL10001"]
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (600, 660)
    assert client.get("/api/reorder").json()["safety_days"] == 3
    assert [e["details"]["safety_days"] for e in _audit(client, "settings.reorder")] == [[7, 3]]

    # parts in the plan without delivery days are listed, but have no suggestion
    other = _rows(client)["WF10001"]
    assert other["lead_days"] is None and other["suggested_min_level"] is None and other["differs"] is False


def test_fractional_use_rounds_up(client):
    """WF10001 is 2.575 per hatrack: 5.15 a set. 100 sets a month = 17.1666.. a day."""
    _plan(client, _t2(client), 100)
    _lead(client, "WF10001", 1)
    row = _rows(client)["WF10001"]
    assert row["per_day"] == pytest.approx(17.1667)
    assert row["suggested_critical_level"] == 18  # 17.17 up
    assert row["suggested_min_level"] == 138  # 8 x 17.1666.. = 137.33 up


@pytest.mark.parametrize("plan, lead, critical, low", [
    (250, 30, 500, 617),   # 250 x 2 / 30 = 16.666.. a day; x 30 days is exactly 500
    (4, 30, 8, 10),        # 8/30 a day x 30 = 8 exactly
    (5, 30, 10, 13),       # 1/3 a day x 30 = 10 exactly; x 37 = 12.33 -> 13
    (20, 3, 4, 14),        # 4/3 a day x 3 = 4 exactly; x 10 = 13.33 -> 14
])
def test_an_exact_whole_number_is_not_rounded_up_one_more(client, plan, lead, critical, low):
    """Daily use like 16.666.. can't be written exactly; the suggestion must still be the exact ceiling."""
    _plan(client, _t2(client), plan)
    _lead(client, "AL10001", lead)
    exact = Fraction(plan * 2, 30)
    assert (math.ceil(exact * lead), math.ceil(exact * (lead + 7))) == (critical, low)
    row = _rows(client)["AL10001"]
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (critical, low)


def test_lead_days_0_gives_critical_0(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 0)
    row = _rows(client)["AL10001"]
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (0, 140)


# ---------- 2. what counts ----------

def _new_item(c, code, lines):
    r = c.post("/api/parts", json={"part_no": code, "part_name": code, "unit": "Nos", "category": "Finished Good"})
    assert r.status_code == 201, r.text
    r = c.post("/api/items", json={"part_id": r.json()["id"]})
    assert r.status_code == 201, r.text
    item = r.json()
    for part_id, qty in lines:
        assert c.post(f"/api/items/{item['id']}/lines", json={"part_id": part_id, "qty": qty}).status_code == 201
    return item


def test_two_planned_sets_add_up_and_inactive_or_zero_sets_add_nothing(client):
    t2 = _plan(client, _t2(client), 300)
    lh = _items(client)["AS-60110"]
    _lead(client, "AL10001", 30)
    r = client.post("/api/sets", json={"code": "LH-ONLY", "name": "LH only", "monthly_plan": 60,
                                       "lines": [{"item_id": lh["id"], "qty": 1}]})
    assert r.status_code == 201, r.text
    lh_only = r.json()
    assert lh_only["monthly_plan"] == 60
    row = _rows(client)["AL10001"]
    assert row["per_day"] == 22  # 20 + 60 x 1 / 30
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (660, 814)

    # an inactive set adds nothing
    assert client.post(f"/api/sets/{lh_only['id']}/status", json={"status": "Inactive"}).status_code == 200
    assert _rows(client)["AL10001"]["per_day"] == 20
    client.post(f"/api/sets/{lh_only['id']}/status", json={"status": "Active"})
    assert _rows(client)["AL10001"]["per_day"] == 22

    # plan 0 adds nothing
    _plan(client, client.get(f"/api/sets/{lh_only['id']}").json(), 0)
    assert _rows(client)["AL10001"]["per_day"] == 20
    assert [s["code"] for s in client.get("/api/reorder").json()["sets"]] == ["T2-SET"]

    # T2 inactive too: nothing planned at all
    assert client.post(f"/api/sets/{t2['id']}/status", json={"status": "Inactive"}).status_code == 200
    assert client.get("/api/reorder").json()["rows"] == []


def test_inactive_item_lines_and_inactive_parts(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    lh = client.get(f"/api/items/{_items(client)['AS-60110']['id']}").json()
    line = next(x for x in lh["lines"] if x["part_no"] == "AL10001")
    r = client.post(f"/api/items/{lh['id']}/lines/{line['id']}/status", json={"status": "Inactive"})
    assert r.status_code == 200, r.text
    row = _rows(client)["AL10001"]
    assert row["per_day"] == 10  # the RH hatrack only
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (300, 370)

    # an inactive part is not listed even though a planned set uses it
    p = _part(client, "AL10001")
    assert client.post(f"/api/parts/{p['id']}/status", json={"status": "Inactive"}).status_code == 200
    assert "AL10001" not in _rows(client)


def test_an_item_with_no_active_lines_in_a_planned_set_does_not_break_the_list(client):
    al = _part(client, "AL10001")
    item = _new_item(client, "EMPTY-FG", [(al["id"], 4)])
    item = client.get(f"/api/items/{item['id']}").json()
    client.post(f"/api/items/{item['id']}/lines/{item['lines'][0]['id']}/status", json={"status": "Inactive"})
    r = client.post("/api/sets", json={"code": "EMPTY-SET", "name": "Nothing", "monthly_plan": 30,
                                       "lines": [{"item_id": item["id"], "qty": 1}]})
    assert r.status_code == 201, r.text
    assert client.get("/api/reorder").status_code == 200
    assert "AL10001" not in _rows(client)


def test_qty_of_item_in_the_set_multiplies(client):
    al = _part(client, "AL10001")
    item = _new_item(client, "FG-X", [(al["id"], 1.5)])
    r = client.post("/api/sets", json={"code": "X-SET", "name": "X", "monthly_plan": 10,
                                       "lines": [{"item_id": item["id"], "qty": 4}]})
    assert r.status_code == 201, r.text
    _lead(client, "AL10001", 7)
    row = _rows(client)["AL10001"]
    assert row["per_day"] == 2  # 10 x 4 x 1.5 / 30
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (14, 28)


# ---------- 3. apply ----------

def test_apply_writes_the_server_levels_and_one_audit_entry(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    _lead(client, "WF10001", 1)
    ids = [_part(client, "AL10001")["id"], _part(client, "WF10001")["id"]]
    before = len(client.get("/api/audit", params={"limit": 500}).json()["entries"])

    # levels sent by the screen are ignored: the server works them out again
    r = client.post("/api/reorder/apply", json={"part_ids": ids, "min_level": 1, "critical_level": 1,
                                                "levels": {str(ids[0]): {"min_level": 5}}})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 2
    inv = _inventory(client)
    assert (inv["AL10001"]["min_level"], inv["AL10001"]["critical_level"]) == (740, 600)
    assert (inv["WF10001"]["min_level"], inv["WF10001"]["critical_level"]) == (412, 52)  # 51.5 a day: x8, x1 up
    rows = _rows(client)
    assert rows["AL10001"]["differs"] is False and rows["WF10001"]["differs"] is False

    entries = client.get("/api/audit", params={"limit": 500}).json()["entries"]
    assert len(entries) == before + 1
    e = entries[0]
    assert e["action"] == "stock.levels_suggested" and e["username"] == "owner"
    assert "2 parts" in e["summary"] and "AL10001" in e["summary"]
    assert e["details"]["safety_days"] == 7
    assert {p["part_no"]: p["min_level"][1] for p in e["details"]["parts"]} == {"AL10001": "740", "WF10001": "412"}

    # nothing differs any more: applying again writes nothing and records nothing
    r = client.post("/api/reorder/apply", json={"part_ids": ids})
    assert r.status_code == 200 and r.json()["applied"] == 0
    assert len(client.get("/api/audit", params={"limit": 500}).json()["entries"]) == before + 1


def test_a_part_already_at_the_suggestion_is_not_rewritten(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    _lead(client, "WF10001", 1)
    al, wf = _part(client, "AL10001")["id"], _part(client, "WF10001")["id"]
    r = client.put(f"/api/inventory/{al}/settings", json={"min_level": 740, "critical_level": 600})
    assert r.status_code == 200, r.text
    assert _rows(client)["AL10001"]["differs"] is False
    r = client.post("/api/reorder/apply", json={"part_ids": [al, wf]})
    assert r.status_code == 200 and r.json()["applied"] == 1
    e = _audit(client, "stock.levels_suggested")
    assert len(e) == 1 and [p["part_no"] for p in e[0]["details"]["parts"]] == ["WF10001"]
    assert "1 part:" in e[0]["summary"]


def test_apply_refuses_the_whole_request_if_any_part_has_no_suggestion(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    al, wf = _part(client, "AL10001")["id"], _part(client, "WF10001")["id"]  # WF10001: no delivery days
    unplanned = _part(client, "AS-60110")["id"]  # the hatrack itself is in no set's components
    levels = _inventory(client)
    trail = len(client.get("/api/audit", params={"limit": 500}).json()["entries"])
    for ids in ([al, wf], [al, unplanned]):
        r = client.post("/api/reorder/apply", json={"part_ids": ids})
        assert r.status_code == 422, r.text
        assert "no suggestion" in r.json()["detail"]
    # an inactive part has no suggestion either
    _lead(client, "WF10001", 1)
    p = _part(client, "WF10001")
    client.post(f"/api/parts/{p['id']}/status", json={"status": "Inactive"})
    trail += 2  # the two edits above are recorded themselves
    r = client.post("/api/reorder/apply", json={"part_ids": [al, wf]})
    assert r.status_code == 422
    now = _inventory(client)
    assert (now["AL10001"]["min_level"], now["AL10001"]["critical_level"]) == \
        (levels["AL10001"]["min_level"], levels["AL10001"]["critical_level"]) == (0, 0)
    assert _audit(client, "stock.levels_suggested") == []
    assert len(client.get("/api/audit", params={"limit": 500}).json()["entries"]) == trail


def test_apply_with_an_unknown_part_is_refused_plainly(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    al = _part(client, "AL10001")["id"]
    r = client.post("/api/reorder/apply", json={"part_ids": [al, 987654]})
    assert r.status_code in (404, 422), (r.status_code, r.text)
    assert _inventory(client)["AL10001"]["min_level"] == 0


@pytest.mark.parametrize("body", [{}, {"part_ids": []}, {"part_ids": ["x"]}])
def test_apply_needs_a_list_of_parts(client, body):
    r = client.post("/api/reorder/apply", json=body)
    assert r.status_code == 422


@pytest.mark.parametrize("days", [-1, 366, 1.5, "a"])
def test_bad_safety_days_are_refused(client, days):
    r = client.put("/api/reorder/settings", json={"safety_days": days})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Safety days")
    assert client.get("/api/reorder").json()["safety_days"] == 7


# ---------- 4. part source and delivery days ----------

def test_part_put_without_the_fields_keeps_them_and_empty_clears_them(client):
    p = _lead(client, "AL10001", 30, source="OV-MP")
    assert (p["source"], p["lead_days"]) == ("Madhya Pradesh", 30)
    r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, part_name="Renamed rail"))  # an older screen
    assert r.status_code == 200, r.text
    p = _part(client, "AL10001")
    assert (p["part_name"], p["source"], p["lead_days"]) == ("Renamed rail", "Madhya Pradesh", 30)
    r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, source="", lead_days=None))
    assert r.status_code == 200, r.text
    p = _part(client, "AL10001")
    assert (p["source"], p["lead_days"]) == ("", None)
    r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, source=None, lead_days=""))
    assert r.status_code in (200, 422)  # "" for a number: either cleared or refused, never a 500
    assert _part(client, "AL10001")["source"] == ""


@pytest.mark.parametrize("given, stored", [
    ("Ace", "Ace"), ("ace", "Ace"), ("ACE", "Ace"), ("IN", "Indore"), ("indore", "Indore"),
    ("OV-MP", "Madhya Pradesh"), ("ov-blr", "Bangalore"), ("OV", "Outside"), ("  Bangalore ", "Bangalore"),
    ("madhya pradesh", "Madhya Pradesh"),
])
def test_part_sources_and_codes(client, given, stored):
    assert _lead(client, "AL10001", 5, source=given)["source"] == stored


@pytest.mark.parametrize("changes, words", [
    ({"source": "Mumbai"}, "Source must be one of"),
    ({"source": "x" * 41}, "Source is too long"),
    ({"lead_days": 1.5}, "Delivery days must be a whole number"),
    ({"lead_days": -1}, "Delivery days"),
    ({"lead_days": 366}, "Delivery days"),
    ({"lead_days": "15-20"}, "Delivery days must be a whole number"),
])
def test_bad_source_or_delivery_days_are_refused(client, changes, words):
    p = _lead(client, "AL10001", 30, source="Ace")
    r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, **changes))
    assert r.status_code == 422, r.text
    assert words in r.json()["detail"]
    p = _part(client, "AL10001")
    assert (p["source"], p["lead_days"]) == ("Ace", 30)
    r = client.post("/api/parts", json={"part_no": "NEW-1", "part_name": "n", "unit": "Nos", "category": "Hardware",
                                        **changes})
    assert r.status_code == 422 and "NEW-1" not in _parts(client)


def test_delivery_day_limits_are_plain_words(client):
    """-1 and 366 must read like the other messages (no 'Input should be ...')."""
    p = _part(client, "AL10001")
    for days in (-1, 366):
        detail = client.put(f"/api/parts/{p['id']}", json=_part_body(p, lead_days=days)).json()["detail"]
        assert "Input should" not in detail, detail
    detail = client.put("/api/reorder/settings", json={"safety_days": 366}).json()["detail"]
    assert "Input should" not in detail, detail


def test_part_create_with_source_and_lead_days_and_audit(client):
    r = client.post("/api/parts", json={"part_no": "NEW-2", "part_name": "n", "unit": "Nos", "category": "Hardware",
                                        "source": "ov-blr", "lead_days": 20})
    assert r.status_code == 201, r.text
    assert (r.json()["source"], r.json()["lead_days"]) == ("Bangalore", 20)
    p = r.json()
    client.put(f"/api/parts/{p['id']}", json=_part_body(p, lead_days=25))
    e = _audit(client, "part.update")[0]
    assert "Delivery days" in e["summary"]


def test_import_reads_source_codes_and_delivery_days(client):
    files = _xlsx([
        ["Part No.", "Part Name", "Category", "Unit", "Source", "Delivery days"],
        ["AL10001", None, None, None, "OV-MP", 30],
        ["WF10001", None, None, None, "in", "1"],
        ["NEW-10", "Bracket", "Hardware", "Nos", "OV-BLR", 15],
        ["AP10002", None, None, None, None, None],  # blank: unchanged
    ])
    preview = client.post("/api/parts/import", files=files, params={"dry_run": True}).json()
    assert preview["error_count"] == 0, preview
    assert _part(client, "AL10001")["lead_days"] is None  # a dry run saves nothing
    files = _xlsx([
        ["Part No.", "Part Name", "Category", "Unit", "Source", "Delivery days"],
        ["AL10001", None, None, None, "OV-MP", 30],
        ["WF10001", None, None, None, "in", "1"],
        ["NEW-10", "Bracket", "Hardware", "Nos", "OV-BLR", 15],
        ["AP10002", None, None, None, None, None],
    ])
    done = client.post("/api/parts/import", files=files, params={"dry_run": False}).json()
    assert done["error_count"] == 0 and done["created"] == 1 and done["updated"] == 2, done
    parts = _parts(client)
    assert (parts["AL10001"]["source"], parts["AL10001"]["lead_days"]) == ("Madhya Pradesh", 30)
    assert (parts["WF10001"]["source"], parts["WF10001"]["lead_days"]) == ("Indore", 1)
    assert (parts["NEW-10"]["source"], parts["NEW-10"]["lead_days"]) == ("Bangalore", 15)
    assert (parts["AP10002"]["source"], parts["AP10002"]["lead_days"]) == ("", None)

    # export writes both columns back
    ws = load_workbook(io.BytesIO(client.get("/api/parts/export").content)).active
    header = [c.value for c in ws[1]]
    rows = {r[0]: r for r in ws.iter_rows(min_row=2, values_only=True)}
    s, d = header.index("Source"), header.index("Delivery days")
    assert (rows["AL10001"][s], rows["AL10001"][d]) == ("Madhya Pradesh", 30)
    assert (rows["AP10002"][s], rows["AP10002"][d]) == (None, None)


@pytest.mark.parametrize("source, days, words", [
    ("Mumbai", 5, "Source must be one of"),
    ("OV", "15-20", "Delivery days must be a whole number"),
    ("OV", 1.5, "Delivery days must be a whole number"),
    ("OV", -1, "Delivery days must be a whole number from 0 to 365"),
    ("OV", 366, "Delivery days must be a whole number from 0 to 365"),
])
def test_import_with_bad_values_saves_nothing(client, source, days, words):
    files = _xlsx([
        ["Part No.", "Source", "Delivery days"],
        ["WF10001", "Ace", 2],
        ["AL10001", source, days],
    ])
    res = client.post("/api/parts/import", files=files, params={"dry_run": False}).json()
    assert res["error_count"] == 1 and res["errors"][0]["row"] == 3, res
    assert words in res["errors"][0]["message"]
    parts = _parts(client)
    assert (parts["WF10001"]["source"], parts["WF10001"]["lead_days"]) == ("", None)


def test_import_without_the_columns_changes_nothing(client):
    _lead(client, "AL10001", 30, source="Ace")
    files = _xlsx([["Part No.", "Part Name"], ["AL10001", "Rail renamed"]])
    res = client.post("/api/parts/import", files=files, params={"dry_run": False}).json()
    assert res["error_count"] == 0 and res["updated"] == 1, res
    p = _part(client, "AL10001")
    assert (p["part_name"], p["source"], p["lead_days"]) == ("Rail renamed", "Ace", 30)
    files = _xlsx([["Part No.", "Part Name"], ["AL10001", "Rail renamed"]])
    res = client.post("/api/parts/import", files=files, params={"dry_run": False}).json()
    assert res["updated"] == 0 and res["unchanged"] == 1, res


def test_meta_lists_the_sources(client):
    assert client.get("/api/meta").json()["sources"] == ["Ace", "Indore", "Madhya Pradesh", "Bangalore", "Outside"]


# ---------- 5. roles ----------

def test_floor_and_viewer_see_source_and_lead_days_but_no_role_but_owner_reaches_reorder(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30, source="Ace")
    al = _part(client, "AL10001")["id"]
    for role in ("floor", "viewer", "accounts"):
        add_user(role, role)
    for role in ("floor", "viewer", "accounts"):
        c = client_as(role)
        p = {x["part_no"]: x for x in c.get("/api/parts").json()}["AL10001"]
        assert (p["source"], p["lead_days"]) == ("Ace", 30), role
        assert c.get(f"/api/parts/{al}").json()["lead_days"] == 30
        assert c.get("/api/reorder").status_code == 403, role
        assert c.put("/api/reorder/settings", json={"safety_days": 1}).status_code == 403, role
        assert c.post("/api/reorder/apply", json={"part_ids": [al]}).status_code == 403, role
    assert client.get("/api/reorder").json()["safety_days"] == 7
    assert _inventory(client)["AL10001"]["min_level"] == 0
    assert _audit(client, "stock.levels_suggested") == [] and _audit(client, "settings.reorder") == []
    # Floor and Viewer can't edit a part's source or delivery days either
    p = _part(client, "AL10001")
    for role in ("floor", "viewer"):
        r = client_as(role).put(f"/api/parts/{al}", json=_part_body(p, lead_days=1))
        assert r.status_code == 403
    # and Floor can't change the plan of a set
    t2 = _t2(client)
    assert client_as("floor").put(f"/api/sets/{t2['id']}", json=_set_body(t2, monthly_plan=1)).status_code == 403
    assert _t2(client)["monthly_plan"] == 300


def test_reorder_needs_a_login(anon):
    assert anon.get("/api/reorder").status_code == 401
    assert anon.post("/api/reorder/apply", json={"part_ids": [1]}).status_code == 401


# ---------- 7. sets a month ----------

def test_set_plan_kept_when_left_out_and_negative_refused(client):
    t2 = _plan(client, _t2(client), 300)
    r = client.put(f"/api/sets/{t2['id']}", json=_set_body(t2, name="T2 bus"))  # monthly_plan left out
    assert r.status_code == 200, r.text
    assert r.json()["monthly_plan"] == 300 and r.json()["name"] == "T2 bus"
    body = _set_body(t2)
    body.pop("monthly_plan", None)
    assert "monthly_plan" not in body
    assert client.put(f"/api/sets/{t2['id']}", json=body).json()["monthly_plan"] == 300

    r = client.put(f"/api/sets/{t2['id']}", json=_set_body(t2, monthly_plan=-1))
    assert r.status_code == 422 and r.json()["detail"] == "Sets a month can't be negative"
    assert _t2(client)["monthly_plan"] == 300
    r = client.post("/api/sets", json={**_set_body(t2, code="NEG"), "monthly_plan": -5})
    assert r.status_code == 422
    assert "NEG" not in {s["code"] for s in client.get("/api/sets").json()}

    # created without a plan: 0
    r = client.post("/api/sets", json=_set_body(t2, code="NOPLAN"))
    assert r.status_code == 201 and r.json()["monthly_plan"] == 0

    # the change is audited
    e = _audit(client, "set.update")
    assert any(x["details"]["changed"].get("monthly_plan") == ["0", "300"] for x in e), e
    assert any("Sets a month" in x["summary"] for x in e)


def test_set_plan_with_decimals_is_kept_exactly(client):
    t2 = _plan(client, _t2(client), 12.5)
    assert t2["monthly_plan"] == 12.5
    _lead(client, "AL10001", 12)
    row = _rows(client)["AL10001"]
    # 12.5 x 2 / 30 = 0.8333.. a day; x 12 = 10 exactly; x 19 = 15.83 -> 16
    assert (row["suggested_critical_level"], row["suggested_min_level"]) == (10, 16)


# ---------- 6. migration 0007 ----------

def _stop():
    database.state.engine.dispose()
    if database.state.write_engine is not database.state.engine:
        database.state.write_engine.dispose()


def test_migration_0007_down_and_up_keeps_the_data(client):
    from alembic import command

    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30, source="Ace")
    client.put("/api/reorder/settings", json={"safety_days": 3})
    parts_before = {k: v["part_name"] for k, v in _parts(client).items()}
    url = database.state.url
    _stop()
    cfg = migrate.alembic_config(url)

    command.downgrade(cfg, "0006")
    engine = create_engine(url)
    try:
        insp = inspect(engine)
        assert "app_settings" not in insp.get_table_names()
        assert not {"source", "lead_days"} & {c["name"] for c in insp.get_columns("parts")}
        assert "monthly_plan" not in {c["name"] for c in insp.get_columns("item_sets")}
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM parts")).scalar() == len(parts_before)
            assert conn.execute(text("SELECT count(*) FROM item_sets WHERE code = 'T2-SET'")).scalar() == 1
    finally:
        engine.dispose()

    command.upgrade(cfg, "head")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            assert conn.execute(text("SELECT value FROM app_settings WHERE key = 'reorder_safety_days'")).scalar() == "7"
            assert conn.execute(text("SELECT count(*) FROM parts WHERE source <> '' OR lead_days IS NOT NULL")).scalar() == 0
            assert conn.execute(text("SELECT monthly_plan FROM item_sets WHERE code = 'T2-SET'")).scalar() == 0
    finally:
        engine.dispose()

    database.configure(url)
    log_in(client, "owner")
    assert {k: v["part_name"] for k, v in _parts(client).items()} == parts_before
    res = client.get("/api/reorder").json()
    assert res["safety_days"] == 7 and res["rows"] == []
    p = _part(client, "AL10001")
    assert (p["source"], p["lead_days"]) == ("", None)


ADMIN_URL = __import__("os").getenv("TEST_PG_ADMIN_URL", "")


@pytest.mark.skipif(not ADMIN_URL, reason="needs TEST_PG_ADMIN_URL (PostgreSQL administrator)")
def test_the_app_login_reads_and_writes_app_settings_after_upgrading_from_0006(two_logins, monkeypatch):  # noqa: F811
    """Two logins (app/db_roles.py): a database at 0006 is upgraded by the owner login at start-up,
    and the app login can then use the new table and columns."""
    from alembic import command
    from fastapi.testclient import TestClient

    from app.config import settings
    from conftest import HEADERS, PASSWORD

    owner_url, app_url = two_logins
    command.downgrade(migrate.alembic_config(owner_url), "0006")
    monkeypatch.setattr(settings, "migration_database_url", owner_url)
    monkeypatch.setattr(settings, "auto_seed", True)
    monkeypatch.setattr(settings, "cookie_secure", False)
    database.configure(app_url)
    from app.main import app

    with TestClient(app, headers=HEADERS) as c:
        add_user("owner", "owner")
        assert c.post("/api/auth/login", json={"username": "owner", "password": PASSWORD}).status_code == 200
        assert c.get("/api/reorder").json()["safety_days"] == 7
        r = c.put("/api/reorder/settings", json={"safety_days": 4})
        assert r.status_code == 200, r.text
        assert c.get("/api/reorder").json()["safety_days"] == 4
        _plan(c, _t2(c), 300)
        _lead(c, "AL10001", 30, source="IN")
        al = _part(c, "AL10001")["id"]
        r = c.post("/api/reorder/apply", json={"part_ids": [al]})
        assert r.status_code == 200 and r.json()["applied"] == 1, r.text
        inv = _inventory(c)["AL10001"]
        assert (inv["min_level"], inv["critical_level"]) == (680, 600)

    import psycopg

    from app import db_roles

    with psycopg.connect(db_roles._libpq(app_url), autocommit=True) as conn:
        conn.execute("UPDATE app_settings SET value = '5' WHERE key = 'reorder_safety_days'")
        assert conn.execute("SELECT value FROM app_settings").fetchone()[0] == "5"
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DROP TABLE app_settings")


# ---------- 8. the reviewer's fixes (commit b155066; DECISIONS.md, 6 Oct 2026) ----------

def _other_roles():
    for role in ("floor", "viewer", "accounts"):
        add_user(role, role)
    return {role: client_as(role) for role in ("floor", "viewer", "accounts")}


def _trail_size(c):
    return len(c.get("/api/audit", params={"limit": 500}).json()["entries"])


# --- Floor gets sets without "Sets a month" (OPEN_QUESTIONS.md: hidden from Floor until Aadish answers) ---

def test_floor_gets_sets_without_the_monthly_plan_owner_and_accounts_with_it(client):
    """The key is left out of Floor's answers altogether (built without it, not set to 0). Viewer can't open
    sets at all. Owner and Accounts get it, also in the answers to their own changes."""
    t2 = _plan(client, _t2(client), 300)
    others = _other_roles()
    floor, viewer, accounts = others["floor"], others["viewer"], others["accounts"]
    for who, c in (("owner", client), ("accounts", accounts)):
        listed = {s["code"]: s for s in c.get("/api/sets").json()}
        assert listed["T2-SET"]["monthly_plan"] == 300, who
        assert c.get(f"/api/sets/{t2['id']}").json()["monthly_plan"] == 300, who

    r = floor.get("/api/sets")
    assert r.status_code == 200, r.text
    assert r.json() and all("monthly_plan" not in s for s in r.json()), r.json()
    r = floor.get(f"/api/sets/{t2['id']}")
    assert r.status_code == 200, r.text
    assert "monthly_plan" not in r.json(), r.json()
    # everything Floor needs to record the set is still there
    assert r.json()["code"] == "T2-SET" and r.json()["status"] == "Active"
    assert [line["item_code"] for line in r.json()["lines"]] == ["AS-60110", "AS-60111"]
    for path in ("/api/sets", f"/api/sets/{t2['id']}"):
        assert viewer.get(path).status_code == 403, path

    for who, c, code in (("owner", client, "O-SET"), ("accounts", accounts, "A-SET")):
        r = c.post("/api/sets", json={**_set_body(t2, code=code), "monthly_plan": 45})
        assert r.status_code == 201 and r.json()["monthly_plan"] == 45, (who, r.text)
        made = r.json()
        r = c.put(f"/api/sets/{made['id']}", json=_set_body(made, monthly_plan=50))
        assert r.status_code == 200 and r.json()["monthly_plan"] == 50, (who, r.text)
        r = c.post(f"/api/sets/{made['id']}/status", json={"status": "Inactive"})
        assert r.status_code == 200 and r.json()["monthly_plan"] == 50, (who, r.text)
    listed = {s["code"]: s for s in floor.get("/api/sets").json()}
    assert {"T2-SET", "O-SET", "A-SET"} <= set(listed)
    assert not [s for s in listed.values() if "monthly_plan" in s]
    # and Floor still can't change it
    assert floor.put(f"/api/sets/{t2['id']}", json=_set_body(t2, monthly_plan=1)).status_code == 403
    assert _t2(client)["monthly_plan"] == 300


# --- 'Source' and 'Delivery days' are standard Part Master columns; 'Vendor' is not read any more ---

STANDARD_PART_LABELS = [
    "Source", "source", "SOURCE", "Source.",
    "Delivery days", "DELIVERY DAYS", "delivery days.",
    "Delivery time (days)", "delivery time (days).",
    "Lead days", "LEAD DAYS.", "Lead time", "lead time.", "Lead time (days)", "Lead Time (Days).",
]


def test_a_part_column_cant_be_called_source_or_delivery_days(client):
    """Adding or renaming a custom Part Master column to Source, Delivery days or any header the Part Master
    import reads for them (any case, with or without a dot) is refused; nothing is recorded."""
    r = client.post("/api/fields", json={"entity": "part", "label": "Drawing Ref", "type": "text"})
    assert r.status_code == 201, r.text
    field = r.json()
    trail = _trail_size(client)
    for label in STANDARD_PART_LABELS:
        for kind in ("text", "number"):
            r = client.post("/api/fields", json={"entity": "part", "label": label, "type": kind})
            assert r.status_code == 409, (label, kind, r.status_code, r.text)
            assert r.json()["detail"] == f"'{label}' is already a standard column", r.json()
        r = client.put(f"/api/fields/{field['id']}", json={"label": label})
        assert r.status_code == 409, (label, r.status_code, r.text)
        assert r.json()["detail"] == f"'{label}' is already a standard column", r.json()
    assert [f["label"] for f in client.get("/api/fields?entity=part").json()] == ["Drawing Ref"]
    assert _trail_size(client) == trail


def test_party_and_item_line_columns_may_still_be_called_source(client):
    for entity in ("party", "item_line"):
        for label in ("Source", "Delivery days", "Lead time"):
            r = client.post("/api/fields", json={"entity": entity, "label": label, "type": "text"})
            assert r.status_code == 201, (entity, label, r.text)
        assert [f["label"] for f in client.get(f"/api/fields?entity={entity}").json()] == \
            ["Source", "Delivery days", "Lead time"]
    # renaming one of them to another of these names is fine too
    fid = client.get("/api/fields?entity=party").json()[0]["id"]
    r = client.put(f"/api/fields/{fid}", json={"label": "Lead days"})
    assert r.status_code == 200 and r.json()["label"] == "Lead days", r.text


def test_a_part_column_the_import_would_read_as_source_or_delivery_days_is_refused(client):
    """BUG (found 6 Oct 2026): the Part Master import matches headers loosely (tabular.norm drops spaces and
    punctuation), so a custom column called 'Lead-time', 'Delivery-days' or 'Source:' is READ by the import
    as Delivery days / Source, while the custom-column check (services/fields.py) only lower-cases and drops
    dots, so it lets these names through. DECISIONS.md (6 Oct 2026): every header the import reads for
    Source and Delivery days is a standard column name, so no custom column may use them.
    What goes wrong today: a part column 'Lead-time' edited in the Part Master export and imported back is
    silently left as it was (the header is taken for Delivery days, which comes first); in a file without a
    'Delivery days' column its text is read as delivery days ('must be a whole number of days')."""
    from app.routers.parts import IMPORT_COLUMNS
    from app.services.tabular import norm

    read_as_standard = {norm(alias) for field in ("source", "lead_days") for alias in IMPORT_COLUMNS[field]}
    added = ("Lead-time", "Delivery-days", "Source:", "Lead_time", "LeadTime", "Delivery days:")
    renamed = ("Source .", "Lead-time (days)")  # "Source ." is refused when adding a column, not when renaming
    for label in added + renamed:
        assert norm(label) in read_as_standard, label  # the import reads this header as Source / Delivery days
    accepted = []
    for label in added:
        r = client.post("/api/fields", json={"entity": "part", "label": label, "type": "text"})
        if r.status_code != 409:
            accepted.append(f"added '{label}' ({r.status_code})")
    r = client.post("/api/fields", json={"entity": "part", "label": "Drawing Ref", "type": "text"})
    fid = r.json()["id"]
    for label in renamed:
        r = client.put(f"/api/fields/{fid}", json={"label": label})
        if r.status_code != 409:
            accepted.append(f"renamed to '{label}' ({r.status_code})")
    assert accepted == [], "custom part columns the import reads as Source / Delivery days: " + "; ".join(accepted)


def test_every_part_master_import_header_is_a_standard_column_name():
    """A custom part column named like a header the Part Master import reads would be read as that standard
    column, so every such header (loosely: case, spaces and punctuation don't count) is a standard name."""
    from app.routers.parts import IMPORT_COLUMNS
    from app.services.fields import is_standard

    missing = [alias for aliases in IMPORT_COLUMNS.values() for alias in aliases if not is_standard("part", alias)]
    assert missing == []
    assert not is_standard("part", "Drawing No.") and not is_standard("part", "Vendor")


def test_vendor_and_comes_from_are_no_longer_read_by_the_part_master_import(client):
    """'Vendor' is kept for a real vendor list later (option C); 'Comes from' was the screens' old name.
    A file with only Part No. and one of them changes nothing and has no error (not even for 'Mumbai')."""
    _lead(client, "AL10001", 30, source="Ace")
    before = _parts(client)
    for header in ("Vendor", "Comes from"):
        files = _xlsx([["Part No.", header], ["AL10001", "Outside"], ["WF10001", "Mumbai"]])
        for dry in (True, False):
            r = client.post("/api/parts/import", files=files, params={"dry_run": dry})
            assert r.status_code == 200, r.text
            res = r.json()
            assert (res["error_count"], res["created"], res["updated"], res["unchanged"]) == (0, 0, 0, 2), (header, res)
        assert _audit(client, "part.import")[0]["details"]["changed_parts"] == [], header
    assert _parts(client) == before
    assert (before["AL10001"]["source"], before["WF10001"]["source"]) == ("Ace", "")


def test_the_import_file_made_from_aadishs_sheet_still_reads(client):
    """Header row of '~/Downloads/T2 source and delivery days (import).xlsx' (made from Aadish's vendor sheet,
    6 Oct 2026): Source and Delivery days are read; the columns there for reading only change nothing."""
    header = ["Part No.", "Name (only for reading)", "Source", "Delivery days", "Code in your sheet",
              "Time in your sheet", "How it was read"]
    files = _xlsx([header,
                   ["AP10001", "Vertical Support", "Ace", 1, "ACE", None, "ACE/Indore: 1 day (Aadish, 6 Oct)"],
                   ["WF10002", "Not the real name", "Bangalore", 20, "OV-BLR", "15-20", "the longer end"]])
    res = client.post("/api/parts/import", files=files, params={"dry_run": False}).json()
    assert res["error_count"] == 0 and res["updated"] == 2 and res["created"] == 0, res
    parts = _parts(client)
    assert (parts["AP10001"]["source"], parts["AP10001"]["lead_days"]) == ("Ace", 1)
    assert (parts["WF10002"]["source"], parts["WF10002"]["lead_days"]) == ("Bangalore", 20)
    assert parts["WF10002"]["part_name"] == "AC Duct Assy Cover"


# --- an item that can't be produced adds nothing to the suggestions ---

@pytest.mark.parametrize("how", ["item inactive", "its part inactive"])
def test_an_item_that_cant_be_produced_adds_nothing_even_in_a_planned_set(client, how):
    """RH (AS-60111) inactive in Item Master Data, or its own part inactive in Part Master: recording T2-SET is
    refused then, so only the LH counts and every component's daily use halves. Active again: as before."""
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    _lead(client, "WF10001", 1)
    rh = _items(client)["AS-60111"]

    def switch(status):
        if how == "item inactive":
            r = client.put(f"/api/items/{rh['id']}", json={"status": status})
        else:
            r = client.post(f"/api/parts/{rh['part_id']}/status", json={"status": status})
        assert r.status_code == 200, r.text

    def levels(row):
        return row["per_day"], row["suggested_critical_level"], row["suggested_min_level"]

    full = _rows(client)
    assert levels(full["AL10001"]) == (20, 600, 740)
    assert levels(full["WF10001"]) == (51.5, 52, 412)

    switch("Inactive")
    half = _rows(client)
    assert set(half) == set(full)  # LH and RH have the same components
    for part_no, row in full.items():
        assert half[part_no]["per_day"] == pytest.approx(row["per_day"] / 2, abs=1e-4), part_no
    assert levels(half["AL10001"]) == (10, 300, 370)
    assert levels(half["WF10001"]) == (25.75, 26, 206)  # 25.75 a day: x1 = 25.75 -> 26; x8 = 206 exactly
    # applying now uses the LH alone
    al = _part(client, "AL10001")["id"]
    r = client.post("/api/reorder/apply", json={"part_ids": [al]})
    assert r.status_code == 200 and r.json()["applied"] == 1, r.text
    inv = _inventory(client)["AL10001"]
    assert (inv["min_level"], inv["critical_level"]) == (370, 300)

    switch("Active")
    again = _rows(client)
    assert {k: v["per_day"] for k, v in again.items()} == {k: v["per_day"] for k, v in full.items()}
    assert levels(again["AL10001"]) == (20, 600, 740)
    assert again["AL10001"]["differs"] is True  # the stored 370 / 300 were worked out for the LH alone


# --- 'sNaN', 'NaN' and 'Infinity' as delivery days ---

NOT_NUMBERS = ["sNaN", "NaN", "Infinity", "-Infinity", "snan", "nan", "inf", "-inf"]


def test_not_a_number_delivery_days_in_an_import_are_a_plain_row_error(client):
    """Python's Decimal reads all of these as 'numbers'; the import must give the row its plain error (no 500),
    for Excel and CSV, check and real run, and save nothing (all or nothing)."""
    for days in NOT_NUMBERS:
        xlsx = _xlsx([["Part No.", "Source", "Delivery days", "Part Name", "Category", "Unit"],
                      ["WF10001", "Ace", 2, None, None, None],
                      ["AL10001", "OV", days, None, None, None],
                      ["NEW-NAN", "OV", days, "Bracket", "Hardware", "Nos"]])
        csv = {"file": ("parts.csv", ("Part No.,Source,Delivery days,Part Name,Category,Unit\n"
                                      f"WF10001,Ace,2,,,\nAL10001,OV,{days},,,\nNEW-NAN,OV,{days},Bracket,Hardware,Nos\n"
                                      ).encode(), "text/csv")}
        for kind, upload in (("xlsx", xlsx), ("csv", csv)):
            for dry in (True, False):
                r = client.post("/api/parts/import", files=upload, params={"dry_run": dry})
                assert r.status_code == 200, (days, kind, r.status_code, r.text)
                res = r.json()
                assert res["error_count"] == 2 and [e["row"] for e in res["errors"]] == [3, 4], (days, kind, res)
                for e in res["errors"]:
                    assert e["message"] == f"Delivery days must be a whole number of days (got '{days}')", (days, kind, e)
    parts = _parts(client)
    assert (parts["WF10001"]["source"], parts["WF10001"]["lead_days"]) == ("", None)
    assert (parts["AL10001"]["source"], parts["AL10001"]["lead_days"]) == ("", None)
    assert "NEW-NAN" not in parts
    assert _audit(client, "part.import") == []


def test_not_a_number_delivery_days_sent_as_text_to_the_api_are_refused_plainly(client):
    p = _lead(client, "AL10001", 30, source="Ace")
    for days in ("sNaN", "NaN", "Infinity", "-Infinity"):
        r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, lead_days=days))
        assert r.status_code == 422, (days, r.status_code, r.text)
        assert r.json()["detail"] == "Delivery days must be a whole number", (days, r.json())
        r = client.post("/api/parts", json={"part_no": "NEW-NAN", "part_name": "n", "unit": "Nos",
                                            "category": "Hardware", "lead_days": days})
        assert r.status_code == 422, (days, r.status_code, r.text)
        assert r.json()["detail"] == "Delivery days must be a whole number", (days, r.json())
    p = _part(client, "AL10001")
    assert (p["source"], p["lead_days"]) == ("Ace", 30)
    assert "NEW-NAN" not in _parts(client)


def test_bare_nan_and_infinity_in_a_request_get_plain_words_too(client):
    """BUG (found 6 Oct 2026, minor): Python's JSON reader takes the bare words NaN, Infinity and -Infinity as
    numbers (not standard JSON; a browser never sends them, another program can). They are refused, but the
    answer reads 'Delivery days Input should be a finite number': main._MESSAGES has no plain words for
    pydantic's 'finite number' (nor for 'Input should be a valid list', a part list that isn't a list)."""
    p = _part(client, "AL10001")
    sent = []
    for raw in ("NaN", "Infinity", "-Infinity"):
        sent.append((f"PUT /api/parts lead_days={raw}", "PUT", f"/api/parts/{p['id']}",
                     json.dumps(_part_body(p))[:-1] + f', "lead_days": {raw}}}'))
        sent.append((f"PUT /api/reorder/settings safety_days={raw}", "PUT", "/api/reorder/settings",
                     f'{{"safety_days": {raw}}}'))
    sent.append(('POST /api/reorder/apply part_ids="x"', "POST", "/api/reorder/apply", '{"part_ids": "x"}'))
    leaks = []
    for what, method, path, body in sent:
        r = client.request(method, path, content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 422, (what, r.status_code, r.text)
        if "Input should" in r.json()["detail"]:
            leaks.append(f"{what}: {r.json()['detail']!r}")
    assert _part(client, "AL10001")["lead_days"] is None
    assert client.get("/api/reorder").json()["safety_days"] == 7
    assert leaks == [], "not plain words:\n" + "\n".join(leaks)


# --- plain messages: limits in Indian format, list sizes, the field's name instead of a list position ---

def test_limit_messages_are_plain_words_in_indian_format(client):
    p = _part(client, "AL10001")
    r = client.put(f"/api/parts/{p['id']}", json=_part_body(p, lead_days=366))
    assert r.status_code == 422 and r.json()["detail"] == "Delivery days can't be more than 365", r.text
    r = client.post("/api/parts", json={"part_no": "NEW-366", "part_name": "n", "unit": "Nos", "category": "Hardware",
                                        "lead_days": 366})
    assert r.status_code == 422 and r.json()["detail"] == "Delivery days can't be more than 365", r.text
    r = client.put("/api/reorder/settings", json={"safety_days": 366})
    assert r.status_code == 422 and r.json()["detail"] == "Safety days can't be more than 365", r.text

    t2 = _t2(client)
    for plan in (2000000, 1000000.5):
        r = client.put(f"/api/sets/{t2['id']}", json=_set_body(t2, monthly_plan=plan))
        assert r.status_code == 422 and r.json()["detail"] == "Sets a month can't be more than 10,00,000", (plan, r.text)
    r = client.post("/api/sets", json={**_set_body(t2, code="BIG"), "monthly_plan": 2000000})
    assert r.status_code == 422 and r.json()["detail"] == "Sets a month can't be more than 10,00,000", r.text
    assert _t2(client)["monthly_plan"] == 0
    assert "BIG" not in {s["code"] for s in client.get("/api/sets").json()}
    assert "NEW-366" not in _parts(client)
    # the limits themselves are allowed
    assert _plan(client, t2, 1000000)["monthly_plan"] == 1000000
    assert _lead(client, "AL10001", 365)["lead_days"] == 365


@pytest.mark.parametrize("body, detail", [
    ({"part_ids": []}, "Part list needs at least one entry"),
    ({"part_ids": ["x"]}, "Part list must be a whole number"),
    ({"part_ids": [1, "x"]}, "Part list must be a whole number"),
    ({"part_ids": list(range(1, 5002))}, "Part list can't have more than 5,000 entries"),
    ({}, "Part list is required"),
])
def test_apply_messages_name_the_part_list_not_a_position_in_it(client, body, detail):
    r = client.post("/api/reorder/apply", json=body)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == detail, r.json()
    assert not r.json()["detail"][:1].isdigit()  # '0 must be a whole number' was the position in the list
    assert _audit(client, "stock.levels_suggested") == []


def test_apply_with_exactly_5000_parts_passes_the_size_check(client):
    r = client.post("/api/reorder/apply", json={"part_ids": list(range(1, 5001))})
    assert r.status_code == 422, r.text
    assert "of these parts have no suggestion" in r.json()["detail"], r.json()  # nothing is planned yet
    assert r.json()["reload"] is True


# --- a part without a suggestion: '1 of these parts has', and the screen reloads ---

def test_apply_with_one_part_that_has_no_suggestion_says_so_and_asks_for_a_reload(client):
    _plan(client, _t2(client), 300)
    _lead(client, "AL10001", 30)
    al, wf = _part(client, "AL10001")["id"], _part(client, "WF10001")["id"]  # WF10001: no delivery days
    unplanned = _part(client, "AS-60110")["id"]  # the hatrack itself is no set's component
    trail = _trail_size(client)
    for ids in ([wf], [al, wf], [987654], [al, 987654], [unplanned]):
        r = client.post("/api/reorder/apply", json={"part_ids": ids})
        assert r.status_code == 422, (ids, r.text)
        assert r.json()["detail"] == (
            "1 of these parts has no suggestion now (no delivery days, not in a planned set, inactive or not found). "
            "The list has been loaded again: check it and try again."), r.json()
        assert r.json()["reload"] is True
    r = client.post("/api/reorder/apply", json={"part_ids": [al, wf, unplanned]})
    assert r.status_code == 422 and r.json()["detail"].startswith("2 of these parts have no suggestion now"), r.text
    assert r.json()["reload"] is True
    assert _trail_size(client) == trail and _inventory(client)["AL10001"]["min_level"] == 0

    # LH and RH both out of production: the planned set uses nothing, so AL10001 has no suggestion now either
    for code in ("AS-60110", "AS-60111"):
        assert client.put(f"/api/items/{_items(client)[code]['id']}", json={"status": "Inactive"}).status_code == 200
    assert _rows(client) == {}
    r = client.post("/api/reorder/apply", json={"part_ids": [al]})
    assert r.status_code == 422 and r.json()["detail"].startswith("1 of these parts has no suggestion now"), r.text
    assert r.json()["reload"] is True
    assert _inventory(client)["AL10001"]["min_level"] == 0
    assert _audit(client, "stock.levels_suggested") == []


# --- safety days: each audit entry has the true old value ---

def test_safety_days_saved_twice_in_a_row_are_audited_with_the_true_old_values(client):
    for days in (3, 5, 5):
        r = client.put("/api/reorder/settings", json={"safety_days": days})
        assert r.status_code == 200 and r.json()["safety_days"] == days, r.text
    entries = sorted(_audit(client, "settings.reorder"), key=lambda e: e["id"])
    assert [e["details"]["safety_days"] for e in entries] == [[7, 3], [3, 5]]  # the same value again: no entry
    assert [e["summary"] for e in entries] == ["Safety days for suggested levels: 7 -> 3",
                                               "Safety days for suggested levels: 3 -> 5"]
    assert client.get("/api/reorder").json()["safety_days"] == 5


@pytest.mark.skipif(not ON_POSTGRES, reason="row locks: PostgreSQL only")
def test_two_safety_day_saves_at_the_same_moment_queue_up_and_audit_the_true_old_values(client):
    """Two owners save at the same moment while the setting's row is locked. Each save must read the old value
    only once it holds the row (reorder.safety_days(lock=True)), so the entries chain up: 7 -> a, a -> b.
    Without the lock both would read 7: [7, 3] and [7, 5]."""
    add_user("owner2", "owner")
    browsers = {3: client_as("owner"), 5: client_as("owner2")}
    codes = {}

    def save(days):
        codes[days] = browsers[days].put("/api/reorder/settings", json={"safety_days": days}).status_code

    holder = database.write_session()
    threads = [threading.Thread(target=save, args=(days,)) for days in (3, 5)]
    try:
        holder.execute(text("SELECT value FROM app_settings WHERE key = 'reorder_safety_days' FOR UPDATE"))
        for t in threads:
            t.start()
        for t in threads:
            t.join(1.5)
        assert all(t.is_alive() for t in threads), "both saves should wait for the setting's row"
    finally:
        holder.rollback()
        holder.close()
    for t in threads:
        t.join(30)
    assert codes == {3: 200, 5: 200}, codes
    chain = [e["details"]["safety_days"] for e in sorted(_audit(client, "settings.reorder"), key=lambda e: e["id"])]
    assert len(chain) == 2 and chain[0][0] == 7 and chain[1][0] == chain[0][1], chain
    assert {chain[0][1], chain[1][1]} == {3, 5}
    assert client.get("/api/reorder").json()["safety_days"] == chain[1][1]


# --- applying stores the exact numbers ---

def test_applied_levels_are_stored_exactly_and_audited_as_plain_text(client):
    from app.models import Inventory

    t2 = _plan(client, _t2(client), 250)  # 16.666.. a day: critical exactly 500 (not 501), low 617
    _lead(client, "AL10001", 30)
    al = _part(client, "AL10001")["id"]

    def stored():
        db = database.write_session()
        try:
            inv = db.get(Inventory, al)
            return inv.min_level, inv.critical_level
        finally:
            db.close()

    def stored_as_text():
        if not ON_POSTGRES:
            return tuple(str(v) for v in stored())
        engine = create_engine(TEST_DATABASE_URL)
        try:
            with engine.connect() as conn:
                return tuple(conn.execute(text("SELECT min_level::text, critical_level::text FROM inventory "
                                               "WHERE part_id = :p"), {"p": al}).one())
        finally:
            engine.dispose()

    r = client.post("/api/reorder/apply", json={"part_ids": [al]})
    assert r.status_code == 200 and r.json()["applied"] == 1, r.text
    low, critical = stored()
    assert isinstance(low, Decimal) and isinstance(critical, Decimal)
    assert (low, critical) == (Decimal("617"), Decimal("500"))
    assert stored_as_text() == ("617.0000", "500.0000")
    e = _audit(client, "stock.levels_suggested")[0]
    assert e["details"]["parts"] == [{"part_no": "AL10001", "min_level": ["0", "617"], "critical_level": ["0", "500"]}]
    assert e["details"]["safety_days"] == 7

    # a much bigger plan: the old values are the stored ones, big numbers in Indian format
    _plan(client, client.get(f"/api/sets/{t2['id']}").json(), 100000)  # 6666.66.. a day
    r = client.post("/api/reorder/apply", json={"part_ids": [al]})
    assert r.status_code == 200 and r.json()["applied"] == 1, r.text
    assert stored() == (Decimal("246667"), Decimal("200000"))
    assert stored_as_text() == ("246667.0000", "200000.0000")
    e = _audit(client, "stock.levels_suggested")[0]
    assert e["details"]["parts"] == [{"part_no": "AL10001", "min_level": ["617", "2,46,667"],
                                      "critical_level": ["500", "2,00,000"]}]
    row = _rows(client)["AL10001"]
    assert (row["min_level"], row["critical_level"], row["differs"]) == (246667, 200000, False)
