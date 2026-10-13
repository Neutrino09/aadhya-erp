"""Excel/CSV import and export helpers.

Imports find the header row automatically (it may sit below title rows, as in
Ace's cost break-up sheets) and match headers loosely: "Part No.", "Part No"
and "PART NO" are the same column.
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import date, datetime
from typing import Any, Iterable, Optional

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .common import Invalid

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
HEADER_SCAN_ROWS = 25


def norm(header: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header or "").lower())


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value
    if isinstance(value, datetime):
        return value.date()
    return value


def _rows_from_upload(filename: str, content: bytes) -> list[tuple[str, list[list[Any]]]]:
    """Return [(sheet name, rows)] for every sheet in the upload."""
    name = (filename or "").lower()
    if len(content) > MAX_BYTES:
        raise Invalid("The file is too large (5 MB max)")
    if name.endswith((".xlsx", ".xlsm")):
        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001 - any parse error means a bad file
            raise Invalid("Couldn't read this Excel file. Save it as .xlsx and try again.") from exc
        sheets = []
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            sheets.append((ws.title, rows))
        wb.close()
        return sheets
    if name.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")
        return [("CSV", [row for row in csv.reader(io.StringIO(text))])]
    raise Invalid("Upload an Excel (.xlsx) or CSV file")


def read_table(
    filename: str, content: bytes, columns: dict[str, Iterable[str]], key_field: str
) -> list[tuple[int, dict[str, Any]]]:
    """Read rows as {field: value}, matching headers to `columns` aliases.

    `key_field` is the column that must be present; the first row (in any sheet)
    that contains it is taken as the header row.
    """
    alias_to_field: dict[str, str] = {}
    for field, aliases in columns.items():
        for alias in aliases:
            alias_to_field.setdefault(norm(alias), field)
    key_aliases = {norm(a) for a in columns[key_field]}

    for _sheet, rows in _rows_from_upload(filename, content):
        header_index = None
        for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
            if any(norm(cell) in key_aliases for cell in row):
                header_index = i
                break
        if header_index is None:
            continue
        mapping: dict[int, str] = {}
        for col, cell in enumerate(rows[header_index]):
            field = alias_to_field.get(norm(cell))
            if field and field not in mapping.values():
                mapping[col] = field
        result = []
        for offset, row in enumerate(rows[header_index + 1:], start=header_index + 2):
            record = {}
            for col, field in mapping.items():
                record[field] = _clean(row[col]) if col < len(row) else None
            if all(v in (None, "") for v in record.values()):
                continue
            result.append((offset, record))
            if len(result) > MAX_ROWS:
                raise Invalid(f"Too many rows (max {MAX_ROWS})")
        return result
    first_alias = next(iter(columns[key_field]))
    raise Invalid(f"Couldn't find a '{first_alias}' column header in the file")


def text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def number(value: Any, label: str) -> Optional[float]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, (int, float)):
        result = float(value)
    else:
        try:
            result = float(str(value).replace(",", "").replace("₹", "").strip())
        except ValueError as exc:
            raise Invalid(f"{label} must be a number (got '{value}')") from exc
    if not math.isfinite(result):  # "nan", "inf": Python reads them as numbers, they aren't quantities
        raise Invalid(f"{label} must be a number (got '{value}')")
    return result


HEADER_FILL = PatternFill("solid", fgColor="1D2D3E")
HEADER_FONT = Font(bold=True, color="FFFFFF")
TOTAL_FONT = Font(bold=True)


def write_xlsx(
    sheet_title: str,
    headers: list[tuple[str, int, str]],
    rows: list[list[Any]],
    *,
    total_row: Optional[list[Any]] = None,
) -> bytes:
    """headers = [(label, width, kind)] where kind is text | qty | money | date."""
    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\\/*?:\[\]]", "-", sheet_title)[:31] or "Sheet1"
    ws.append([h[0] for h in headers])
    for col, (_label, width, _kind) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center")
        ws.column_dimensions[get_column_letter(col)].width = width
    for row in rows:
        ws.append(row)
    if total_row is not None:
        ws.append(total_row)
        for col in range(1, len(headers) + 1):
            ws.cell(row=ws.max_row, column=col).font = TOTAL_FONT
    for col, (_label, _width, kind) in enumerate(headers, start=1):
        fmt = {"money": "#,##0.00", "date": "DD-MMM-YYYY"}.get(kind)
        if fmt:
            for r in range(2, ws.max_row + 1):
                ws.cell(row=r, column=col).number_format = fmt
    ws.freeze_panes = "A2"
    # openpyxl stores a string that starts with "=" as a FORMULA. A name, address or note typed into the app must stay
    # text when the owner opens the file (it could be =HYPERLINK(...)), so every formula cell is written as text.
    for row in ws.iter_rows():
        for cell in row:
            if cell.data_type == "f":
                cell.data_type = "s"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def as_date(value: Any) -> Optional[date]:
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError as exc:
        raise Invalid(f"'{value}' is not a date (use YYYY-MM-DD)") from exc
