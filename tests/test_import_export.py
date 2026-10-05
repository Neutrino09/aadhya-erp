"""Excel import/export round trips."""
import io

from openpyxl import Workbook, load_workbook


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _upload(content, name="file.xlsx"):
    return {"file": (name, content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}


def test_parts_export_and_import_round_trip(client):
    r = client.get("/api/parts/export")
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert header == ["Part No.", "Part Name", "Description", "Category", "Unit", "Status", "Source", "Delivery days"]
    assert ws.max_row == 50

    content = _xlsx([
        ["Part No.", "Part Name", "Category", "Unit"],
        ["AP10002", "Air Vent (PP)", "Plastic Moulded", "Nos"],  # update
        ["NEW-100", "Bracket", "Sheet Metal", "nos"],  # create
        ["NEW-101", "Duct", "ABS Part", "Nos"],  # create
    ])
    preview = client.post("/api/parts/import", files=_upload(content), params={"dry_run": True}).json()
    assert preview == {**preview, "created": 2, "updated": 1, "error_count": 0}
    assert len(client.get("/api/parts").json()) == 49  # dry run saved nothing

    done = client.post("/api/parts/import", files=_upload(content), params={"dry_run": False}).json()
    assert done["created"] == 2 and done["updated"] == 1
    parts = {p["part_no"]: p for p in client.get("/api/parts").json()}
    assert parts["AP10002"]["part_name"] == "Air Vent (PP)"
    assert parts["NEW-100"]["unit"] == "Nos"


def test_import_with_errors_saves_nothing(client):
    content = _xlsx([
        ["Part No", "Part Name", "Category", "Unit"],
        ["OK-1", "Fine", "Hardware", "Nos"],
        ["OK-1", "Duplicate", "Hardware", "Nos"],
        ["NEW-2", "", "Hardware", "Nos"],
    ])
    result = client.post("/api/parts/import", files=_upload(content), params={"dry_run": False}).json()
    assert result["error_count"] == 2
    assert result["errors"][0]["row"] == 3 and "appears twice" in result["errors"][0]["message"]
    assert "needs Part Name" in result["errors"][1]["message"]
    assert "OK-1" not in {p["part_no"] for p in client.get("/api/parts").json()}


def test_item_import_finds_header_below_title_rows(client, make_part=None):
    fg = client.post("/api/parts", json={"part_no": "AS-60200", "part_name": "Test Hatrack", "category": "Finished Good",
                                         "unit": "Nos"}).json()
    item = client.post("/api/items", json={"part_id": fg["id"]}).json()
    content = _xlsx([
        ["HATRACK T2 - UPDATED BOM COST"],
        ["S.NO", "Part No", "Item Description", "Material", "Qty", "UOM", "Price", "Total Price"],
        [1, "AP10001", "Vertical Support", "Nylon", 5, "Nos", 60, 300],
        [2, "AL10002", "Front Side Rail Profile", "AL-6063", 1, "NOS", 3255.32, 3255.32],
        [3, "NEWPART-9", "Brand new clip", "MS", 4, "Nos", 2, 8],
        [None, None, "Total Cost", None, None, None, None, 3563.32],
    ])
    blocked = client.post(f"/api/items/{item['id']}/import", files=_upload(content), params={"dry_run": True}).json()
    assert blocked["error_count"] == 1 and "isn't in Part Master" in blocked["errors"][0]["message"]

    done = client.post(
        f"/api/items/{item['id']}/import", files=_upload(content),
        params={"dry_run": False, "create_missing_parts": True},
    ).json()
    assert done["created"] == 3 and done["parts_created"] == 1 and done["skipped"] == 1
    detail = client.get(f"/api/items/{item['id']}").json()
    assert [line["part_no"] for line in detail["lines"]] == ["AP10001", "AL10002", "NEWPART-9"]
    assert detail["total_cost"] == 3563.32

    # unit mismatch against Part Master is an error
    wrong_unit = _xlsx([["Part No.", "Qty", "Unit"], ["AP10001", 5, "Kg"]])
    r = client.post(f"/api/items/{item['id']}/import", files=_upload(wrong_unit), params={"dry_run": True}).json()
    assert "doesn't match Part Master unit" in r["errors"][0]["message"]


def test_item_export_has_spreadsheet_columns_and_sum(client):
    item = client.get("/api/items").json()[0]
    r = client.get(f"/api/items/{item['id']}/export")
    ws = load_workbook(io.BytesIO(r.content)).active
    header = [c.value for c in ws[1]]
    assert header[:9] == ["Sr. No.", "Part No.", "Component Name", "Material", "Qty", "Unit", "Rate/nos", "Cost", "Remark"]
    last = [c.value for c in ws[ws.max_row]]
    assert last[2] == "Sum (active lines)" and last[7] == 17547.96


def test_stock_count_import_sets_quantities_and_levels(client):
    content = _xlsx([
        ["Part No.", "Counted Qty", "Low Level", "Critical Level"],
        ["AP10002", 500, 120, 60],
        ["AM103121", 2000, None, None],
        ["NOPE-1", 5, None, None],
    ])
    result = client.post("/api/inventory/import", files=_upload(content), params={"dry_run": False}).json()
    assert result["error_count"] == 1  # unknown part -> whole file rejected
    content = _xlsx([
        ["Part No.", "Counted Qty", "Low Level", "Critical Level"],
        ["AP10002", 500, 120, 60],
        ["AM103121", 2000, None, None],
    ])
    result = client.post("/api/inventory/import", files=_upload(content), params={"dry_run": False}).json()
    assert result["adjusted"] == 2 and result["settings_updated"] == 1
    rows = {r["part_no"]: r for r in client.get("/api/inventory").json()}
    assert rows["AP10002"]["qty_on_hand"] == 500 and rows["AP10002"]["critical_level"] == 60
    assert rows["AM103121"]["qty_on_hand"] == 2000


def test_csv_import(client):
    csv_bytes = "Party Code,Party Name,Party Type,Email\nACE,Ace Engineerings & Chemicals,Supplier,ace@example.com\n".encode()
    r = client.post("/api/parties/import", files={"file": ("parties.csv", csv_bytes, "text/csv")},
                    params={"dry_run": False}).json()
    assert r["created"] == 1
    assert client.get("/api/parties").json()[0]["party_name"] == "Ace Engineerings & Chemicals"


def test_every_export_imports_back_cleanly(client):
    """An exported file can be edited and imported again without errors or false changes."""
    c = client
    c.post("/api/parties", json={"party_code": "FML", "party_name": "Force Motors Ltd", "party_type": "Customer"})
    vent = next(p for p in c.get("/api/parts").json() if p["part_no"] == "AP10002")
    c.post("/api/inventory/receipt", json={"part_id": vent["id"], "qty": 30, "rate": 155})
    c.put(f"/api/inventory/{vent['id']}/settings", json={"min_level": 60, "critical_level": 30, "rate": 155})
    item = c.get("/api/items").json()[0]

    for export, target in [
        ("/api/parts/export", "/api/parts/import"),
        ("/api/parties/export", "/api/parties/import"),
        (f"/api/items/{item['id']}/export", f"/api/items/{item['id']}/import"),
        ("/api/inventory/export", "/api/inventory/import"),
    ]:
        content = c.get(export).content
        result = c.post(target, files=_upload(content), params={"dry_run": True}).json()
        assert result["error_count"] == 0, (export, result["errors"])
        changed = {k: result.get(k) for k in ("created", "updated", "adjusted", "settings_updated", "parts_created")}
        if "items" in export:
            assert result["skipped"] == 1 and result["unchanged"] == 47  # the Sum row is skipped
        assert not any(changed.values()), (export, changed)
