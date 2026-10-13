"""Fixes from the review of the party details (13 Oct 2026): Excel numbers, formulas, savepoints, column-name warning."""
import io
import logging

import openpyxl
import pytest

from app import main
from app.services.tabular import write_xlsx
from conftest import add_user, client_as

BASE = ["Party Code", "Party Name", "Party Type"]


def _xlsx(header, *rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(header)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("parties.xlsx", buf.getvalue())}


def test_every_export_writes_text_that_starts_with_equals_as_text():
    data = write_xlsx("T", [("Name", 10, "text"), ("Qty", 5, "qty")], [["=HYPERLINK(\"http://x\",\"y\")", 1], ["=1+1", 2], ["+1", 3]],
                      total_row=["=SUM(B2:B3)", 6])
    ws = openpyxl.load_workbook(io.BytesIO(data)).active
    cells = [c for row in ws.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type == "f"]
    assert ws["A2"].value == '=HYPERLINK("http://x","y")' and ws["A3"].value == "=1+1" and ws["A5"].value == "=SUM(B2:B3)"


def test_a_long_account_number_typed_as_a_number_in_excel_is_refused_not_stored_wrong(client):
    header = BASE + ["Account Number", "IFSC"]
    r = client.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", 1.2345678901234567e16, "HDFC0001234"]),
                    params={"dry_run": False}).json()
    assert r["error_count"] == 1 and "Format the Account Number column as Text" in r["errors"][0]["message"]
    assert client.get("/api/parties").json() == []
    ok = client.post("/api/parties/import", files=_xlsx(header, ["X1", "X", "Customer", 501001234567, "HDFC0001234"]),
                     params={"dry_run": False}).json()  # 12 digits survive a number cell exactly
    assert ok["error_count"] == 0 and client.get("/api/parties").json()[0]["bank_account_no"] == "501001234567"
    text_cell = client.post("/api/parties/import", files=_xlsx(header, ["X2", "Y", "Customer", "123456789012345678", "HDFC0001234"]),
                            params={"dry_run": False}).json()  # 18 digits as text are exact
    assert text_cell["error_count"] == 0


def test_a_row_that_fails_in_the_database_undoes_only_itself(client, monkeypatch):
    """Even then the import reports the row and saves nothing of the file (an error stops the whole import), and the
    session stays usable for the next rows."""
    files = _xlsx(BASE + ["GSTIN"], ["A1", "One", "Customer", "27AAPFU0939F1ZV"], ["A2", "Two", "Customer", "27AAPFU0939F1ZV"])
    r = client.post("/api/parties/import", files=files, params={"dry_run": False}).json()
    assert r["error_count"] == 1 and "already used" in r["errors"][0]["message"]
    assert client.get("/api/parties").json() == []


def test_the_app_warns_about_a_custom_column_that_has_a_standard_name(client, caplog):
    from app import database
    from app.models import CustomField

    db = database.write_session()
    try:
        db.add(CustomField(entity="party", field_key="state_old", label="State", field_type="text", sort_order=1))
        db.add(CustomField(entity="party", field_key="transporter", label="Transporter", field_type="text", sort_order=2))
        db.commit()
    finally:
        db.close()
    with caplog.at_level(logging.WARNING, logger="aadhya"):
        main._warn_about_clashing_columns()
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "Party Master: State" in text and "Transporter" not in text


def test_no_warning_when_no_custom_column_clashes(client, caplog):
    with caplog.at_level(logging.WARNING, logger="aadhya"):
        main._warn_about_clashing_columns()
    assert not [r for r in caplog.records if "custom columns" in r.getMessage()]
