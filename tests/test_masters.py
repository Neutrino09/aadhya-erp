"""Part Master, Party Master, custom columns and validation."""


def test_seed_loads_t2_child_bom(client):
    parts = client.get("/api/parts").json()
    assert len(parts) == 49
    by_no = {p["part_no"]: p for p in parts}
    assert by_no["AS-60110"]["category"] == "Finished Good"
    assert by_no["AL10001"]["unit"] == "Nos"  # rails counted as 4.1 m pieces
    assert "TMP-SEALANT" in by_no and "ABS10007" in by_no

    items = client.get("/api/items").json()
    assert [i["item_code"] for i in items] == ["AS-60110", "AS-60111"]
    for item in items:
        assert item["line_count"] == 47
        assert item["total_cost"] == 17547.96  # matches the Child BOM "Total Cost"


def test_part_create_and_duplicates(empty_client):
    c = empty_client
    r = c.post("/api/parts", json={"part_no": "AP10002", "part_name": "Air Vent", "category": "Plastic", "unit": "pcs"})
    assert r.status_code == 201
    assert r.json()["unit"] == "Nos"  # normalized
    assert r.json()["status"] == "Active"

    dup = c.post("/api/parts", json={"part_no": " ap10002 ", "part_name": "Other", "category": "X", "unit": "Nos"})
    assert dup.status_code == 409
    assert "already used" in dup.json()["detail"]

    bad = c.post("/api/parts", json={"part_no": "", "part_name": "", "category": "", "unit": ""})
    assert bad.status_code == 422
    assert bad.json()["errors"][:2] == ["Part No. is required", "Part Name is required"]

    chars = c.post("/api/parts", json={"part_no": "AP<1>", "part_name": "x", "category": "x", "unit": "Nos"})
    assert chars.status_code == 422
    assert chars.json()["detail"].startswith("Part No. can use")


def test_part_edit_status_delete_rules(client):
    parts = {p["part_no"]: p for p in client.get("/api/parts").json()}
    vent = parts["AP10002"]
    assert vent["in_use"] is True  # used in item master lines

    r = client.delete(f"/api/parts/{vent['id']}")
    assert r.status_code == 409
    assert "Inactive" in r.json()["detail"]

    r = client.post(f"/api/parts/{vent['id']}/status", json={"status": "Inactive"})
    assert r.json()["status"] == "Inactive"
    # an inactive part can't receive stock
    r = client.post("/api/inventory/receipt", json={"part_id": vent["id"], "qty": 5})
    assert r.status_code == 422

    new = client.post("/api/parts", json={"part_no": "TEST-1", "part_name": "Temp", "category": "X", "unit": "Nos"}).json()
    assert new["in_use"] is False
    r = client.put(f"/api/parts/{new['id']}", json={**new, "part_no": "TEST-2", "part_name": "Renamed"})
    assert r.status_code == 200 and r.json()["part_no"] == "TEST-2"
    assert client.delete(f"/api/parts/{new['id']}").status_code == 204


def test_unit_locked_after_stock_posted(client):
    parts = {p["part_no"]: p for p in client.get("/api/parts").json()}
    nut = parts["AM103121"]
    client.post("/api/inventory/receipt", json={"part_id": nut["id"], "qty": 100})
    r = client.put(f"/api/parts/{nut['id']}", json={**nut, "unit": "Kg"})
    assert r.status_code == 422
    assert "can't change" in r.json()["detail"]


def test_temporary_codes_can_be_renamed_and_everything_stays_linked(client):
    """The 11 TMP- parts get their real Part No. later, edited in Part Master. Stock, history, item lines,
    the stock list and production must all follow the new number."""
    parts = {p["part_no"]: p for p in client.get("/api/parts").json()}
    temp = [no for no in parts if no.startswith("TMP-")]
    assert len(temp) == 11
    seal = parts["TMP-SEALANT"]

    lh = next(i for i in client.get("/api/items").json() if i["item_code"] == "AS-60110")
    for line in client.get(f"/api/items/{lh['id']}").json()["lines"]:  # stock everything one hatrack needs
        client.post("/api/inventory/receipt", json={"part_id": line["part_id"], "qty": 1000, "rate": line["rate"]})
    assert client.post("/api/production", json={"item_id": lh["id"], "qty": 2}).status_code == 201

    def on_hand():
        return next(r for r in client.get("/api/inventory").json() if r["part_id"] == seal["id"])

    assert on_hand()["qty_on_hand"] == 998  # 1000 received, 1 used per hatrack x 2

    r = client.put(f"/api/parts/{seal['id']}", json={**seal, "part_no": "PU-SEAL-01"})
    assert r.status_code == 200 and r.json()["part_no"] == "PU-SEAL-01"

    row = on_hand()
    assert row["part_no"] == "PU-SEAL-01" and row["qty_on_hand"] == 998
    detail = client.get(f"/api/parts/{seal['id']}").json()
    assert detail["part_no"] == "PU-SEAL-01"
    assert {u["item_code"] for u in detail["used_in"]} == {"AS-60110", "AS-60111"}
    moves = client.get("/api/inventory/transactions", params={"part_id": seal["id"]}).json()
    assert [(m["type"], m["part_no"]) for m in moves] == [("PROD_ISSUE", "PU-SEAL-01"), ("RECEIPT", "PU-SEAL-01")]
    lines = client.get(f"/api/items/{lh['id']}").json()["lines"]
    assert [ln["part_no"] for ln in lines if ln["part_id"] == seal["id"]] == ["PU-SEAL-01"]

    # the old code is free again, and an existing code can't be taken
    assert client.post("/api/parts", json={"part_no": "TMP-SEALANT", "part_name": "x", "category": "X", "unit": "Nos"}).status_code == 201
    taken = client.put(f"/api/parts/{parts['TMP-LED-WIRE']['id']}", json={**parts["TMP-LED-WIRE"], "part_no": "ap10002"})
    assert taken.status_code == 409 and "already used" in taken.json()["detail"]

    # production still works with the new number
    assert client.post("/api/production", json={"item_id": lh["id"], "qty": 1}).status_code == 201
    assert on_hand()["qty_on_hand"] == 997


def test_party_crud(empty_client):
    c = empty_client
    body = {"party_code": "FML", "party_name": "Force Motors Ltd", "party_type": "Customer",
            "contact_person": "Purchase", "phone": "+91 99229 94654", "email": "buyer@example.com"}
    r = c.post("/api/parties", json=body)
    assert r.status_code == 201, r.text
    party = r.json()
    assert c.post("/api/parties", json={**body, "party_code": "fml"}).status_code == 409
    bad = c.post("/api/parties", json={**body, "party_code": "X1", "email": "not-an-email"})
    assert bad.status_code == 422 and bad.json()["detail"].startswith("Email")

    r = c.put(f"/api/parties/{party['id']}", json={**body, "party_name": "Force Motors Limited"})
    assert r.json()["party_name"] == "Force Motors Limited"
    r = c.post(f"/api/parties/{party['id']}/status", json={"status": "Inactive"})
    assert r.json()["status"] == "Inactive"
    assert c.delete(f"/api/parties/{party['id']}").status_code == 204


def test_custom_columns(client):
    r = client.post("/api/fields", json={"entity": "item_line", "label": "Drawing Number", "type": "text"})
    assert r.status_code == 201
    field = r.json()
    assert field["key"] == "drawing_number"
    assert client.post("/api/fields", json={"entity": "item_line", "label": "drawing number"}).status_code == 409
    assert client.post("/api/fields", json={"entity": "part", "label": "Part No."}).status_code == 409

    item = client.get("/api/items").json()[0]
    detail = client.get(f"/api/items/{item['id']}").json()
    line = detail["lines"][0]
    body = {**line, "extra": {"drawing_number": "AS-60131 Rev B"}}
    r = client.put(f"/api/items/{item['id']}/lines/{line['id']}", json=body)
    assert r.json()["extra"]["drawing_number"] == "AS-60131 Rev B"

    num = client.post("/api/fields", json={"entity": "part", "label": "Reorder Qty", "type": "number"}).json()
    part = client.get("/api/parts").json()[0]
    bad = client.put(f"/api/parts/{part['id']}", json={**part, "extra": {num["key"]: "abc"}})
    assert bad.status_code == 422 and "must be a number" in bad.json()["detail"]

    # hiding a column keeps its values
    client.put(f"/api/fields/{field['id']}", json={"active": False})
    detail = client.get(f"/api/items/{item['id']}").json()
    assert detail["lines"][0]["extra"]["drawing_number"] == "AS-60131 Rev B"


def test_client_header_required_for_changes(client):
    from fastapi.testclient import TestClient

    from app.main import app

    bare = TestClient(app)
    r = bare.post("/api/parts", json={"part_no": "X", "part_name": "X", "category": "X", "unit": "Nos"})
    assert r.status_code == 403
    assert bare.get("/api/parts").status_code == 200


def test_optional_login(client):
    from app.config import settings

    settings.app_username, settings.app_password = "office", "s3cret"
    try:
        assert client.get("/api/parts").status_code == 401
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/parts", auth=("office", "s3cret")).status_code == 200
        assert client.get("/api/parts", auth=("office", "wrong")).status_code == 401
    finally:
        settings.app_username, settings.app_password = "", ""
