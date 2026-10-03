"""Shared helpers: errors, number handling and stock status rules."""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

Q4 = Decimal("0.0001")
Q2 = Decimal("0.01")


class AppError(Exception):
    """An error with a message that is safe to show to the user."""

    status_code = 400

    def __init__(self, message: str, *, status_code: int | None = None, data: dict[str, Any] | None = None):
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.data = data or {}


class NotFound(AppError):
    status_code = 404


class Conflict(AppError):
    status_code = 409


class Invalid(AppError):
    status_code = 422


class InsufficientStock(Conflict):
    def __init__(self, shortages: list[dict[str, Any]]):
        super().__init__("Insufficient Stock", data={"shortages": shortages})


def dec(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError) as exc:
        raise Invalid(f"'{value}' is not a number") from exc


def q4(value: Any) -> Decimal:
    return dec(value).quantize(Q4, rounding=ROUND_HALF_UP)


def q2(value: Any) -> Decimal:
    return dec(value).quantize(Q2, rounding=ROUND_HALF_UP)


def f4(value: Any) -> float:
    return float(q4(value))


def f2(value: Any) -> float:
    return float(q2(value))


def key_of(code: str) -> str:
    """Case-insensitive key used for unique Part No. / Party Code checks."""
    return re.sub(r"\s+", " ", code.strip()).upper()


_UNIT_ALIASES = {
    "nos": "Nos", "no": "Nos", "nos.": "Nos", "no.": "Nos", "pcs": "Nos", "pc": "Nos", "piece": "Nos",
    "pieces": "Nos", "each": "Nos",
    "kg": "Kg", "kgs": "Kg", "kilogram": "Kg",
    "mtr": "Mtr", "mtrs": "Mtr", "m": "Mtr", "meter": "Mtr", "metre": "Mtr", "meters": "Mtr", "metres": "Mtr",
    "sqft": "Sqft", "sq ft": "Sqft", "sq.ft": "Sqft", "sq. ft": "Sqft", "sft": "Sqft",
    "sqm": "Sqm", "sq m": "Sqm", "sq.m": "Sqm", "sq mtr": "Sqm", "sq.mtr": "Sqm", "sqmtr": "Sqm",
    "ltr": "Ltr", "l": "Ltr", "litre": "Ltr", "liter": "Ltr", "ltrs": "Ltr",
    "set": "Set", "sets": "Set", "pair": "Pair", "roll": "Roll", "rolls": "Roll",
    "sheet": "Sheet", "sheets": "Sheet", "box": "Box", "pkt": "Pkt", "packet": "Pkt",
}


def normalize_unit(unit: str) -> str:
    """'NOS', 'nos.', 'Pcs' -> 'Nos'; unknown units are kept as typed."""
    cleaned = re.sub(r"\s+", " ", (unit or "").strip())
    return _UNIT_ALIASES.get(cleaned.lower(), cleaned)


# Stock status, in order of severity.
STOCK_STATUS_LABELS = {
    "out": "Out of stock",
    "critical": "Critical",
    "low": "Low",
    "ok": "In stock",
}


def stock_status(qty: Any, min_level: Any, critical_level: Any) -> str:
    qty, min_level, critical_level = dec(qty), dec(min_level), dec(critical_level)
    if qty <= 0:
        return "out"
    if critical_level > 0 and qty <= critical_level:
        return "critical"
    if min_level > 0 and qty <= min_level:
        return "low"
    return "ok"


def is_critical(qty: Any, critical_level: Any) -> bool:
    """At or below the defined critical level (only when a level is set)."""
    critical_level = dec(critical_level)
    return critical_level > 0 and dec(qty) <= critical_level
