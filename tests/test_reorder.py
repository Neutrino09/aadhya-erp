"""Suggested low and critical levels (services/reorder.py, migration 0007; Aadish, 6 Oct 2026).

Daily use = sets a month x the part's qty in one set / 30, over active sets with a plan.
Critical = ceil(daily use x delivery days); Low = ceil(daily use x (delivery days + safety days)).
"""
import io
import math
from fractions import Fraction

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import create_engine, inspect, text

from app import database, migrate
from conftest import add_user, client_as, log_in
from test_db_roles import two_logins  # noqa: F401  (the two-login fixture)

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
        assert "have no suggestion" in r.json()["detail"]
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
