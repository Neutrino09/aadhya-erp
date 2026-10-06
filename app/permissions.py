"""Who is asking. The request guard in main.py puts the logged-in person on request.state.user;
routes ask for it with Depends(current_user) or a role check such as Depends(require_owner)."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from .models import ACCOUNTS, FLOOR, OWNER, VIEWER
from .services.common import AppError


class LoginRequired(AppError):
    status_code = 401

    def __init__(self) -> None:
        super().__init__("Please log in.", data={"login_required": True})


class NotAllowed(AppError):
    status_code = 403


@dataclass(frozen=True)
class CurrentUser:
    id: int
    username: str
    full_name: str
    role: str
    must_change_password: bool
    token: str


def current_user(request: Request) -> CurrentUser:
    user = getattr(request.state, "user", None)
    if user is None:
        raise LoginRequired()
    return user


def require_owner(request: Request) -> CurrentUser:
    user = current_user(request)
    if user.role != OWNER:
        raise NotAllowed("Only the owner can do this.")
    return user


require_owner.roles = frozenset({OWNER})  # read by the test that checks every route has a rule


# ---------- the four roles (CLAUDE.md, and Aadish's answers of 3 Oct 2026 in docs/DECISIONS.md) ----------
#
#   Owner     everything
#   Accounts  sales, parties, rates, reports, master data (parts, item lists, sets), Stock In with rate;
#             no stock count corrections, no low/critical levels, no settings, no users
#   Floor     production (record a set, single item), Stock In without a rate, stock count corrections and
#             the stock-count import (quantities only); never sees rates, costs, sales or customers
#   Viewer    dashboard and stock, read-only, quantities only
#
# Every /api/ route names who may use it with one of the allow() lists below; a test fails for any route
# that doesn't. A route that changes data answers in JSON: for Floor and Viewer any other answer is
# refused after the route has run (main.py), which would hide a change that did happen. Floor and Viewer never receive money or customer fields: main.py filters every JSON
# answer for them through hide_money_and_customers().

MONEY_ROLES = frozenset({OWNER, ACCOUNTS})


def allow(*roles: str):
    """A dependency that lets only these roles through: Depends(allow(OWNER, FLOOR))."""
    allowed = frozenset(roles)

    def check(request: Request) -> CurrentUser:
        user = current_user(request)
        if user.role not in allowed:
            raise NotAllowed(NOT_ALLOWED)
        return user

    check.roles = allowed  # read by the test that checks every route has a rule
    return check


NOT_ALLOWED = "Your login can't do this. Ask the owner if you need it."

ANYONE = allow(OWNER, ACCOUNTS, FLOOR, VIEWER)       # dashboard, stock, parts (money hidden for Floor/Viewer)
MASTER_READ = allow(OWNER, ACCOUNTS, FLOOR)          # item component lists and sets (Floor needs them to produce)
MASTER_WRITE = allow(OWNER, ACCOUNTS)                # parts, item lists, sets; item list export (it has rates)
PARTIES = allow(OWNER, ACCOUNTS)
SALES = allow(OWNER, ACCOUNTS)
PRODUCTION = allow(OWNER, FLOOR)                     # check and record production and sets
PRODUCTION_READ = allow(OWNER, ACCOUNTS, FLOOR)      # production history (a report for Accounts)
STOCK_IN = allow(OWNER, ACCOUNTS, FLOOR)             # Floor without a rate
STOCK_COUNT = allow(OWNER, FLOOR)                    # count corrections and the stock-count import
STOCK_SETTINGS = allow(OWNER, ACCOUNTS)              # Accounts: the rate only, not the levels
SETTINGS = allow(OWNER)                              # custom columns
LEVELS = allow(OWNER)                                # suggested low/critical levels and their safety days
AUDIT = allow(OWNER)                                 # the audit trail


def sees_money(user: CurrentUser) -> bool:
    return user.role in MONEY_ROLES


# The monthly plan (sets a month) is close to the customer's volume. Floor doesn't get it until Aadish
# decides (docs/OPEN_QUESTIONS.md, 6 Oct 2026): the answer is built without it, not filtered afterwards.
PLAN_ROLES = frozenset({OWNER, ACCOUNTS})


def sees_plan(user: CurrentUser) -> bool:
    return user.role in PLAN_ROLES


# Fields that are money, sales or customers. Floor and Viewer get answers BUILT without them (serializers and
# the dashboard take `money`; tests/test_money_flag.py switches this filter off and checks that). The filter below
# stays as a second layer that removes these names from any answer that slips through.
HIDDEN_KEYS = frozenset({
    "rate", "value", "cost", "total_cost", "amount",
    "inventory_value", "critical_value", "total_sales", "month_sales", "sales_count",
    "value_by_category", "recent_sales",
    "party_id", "party_code", "party_name",
    # custom columns: any of them may hold a price ("Vendor Price"), so none reach Floor or Viewer for now
    "extra",
})

# The only downloads (non-JSON answers) Floor and Viewer may get; both drop money themselves.
SAFE_DOWNLOADS = frozenset({"/api/inventory/export", "/api/parts/export"})


def hide_money_and_customers(data):
    """A copy of an API answer without money, sales or customer details. A sale's stock movement keeps
    its quantity (stock went out) but shows as a "Dispatch", without the note, reference and sale id that
    would name the customer or the sale (Aadish, 3 Oct 2026)."""
    if isinstance(data, list):
        return [hide_money_and_customers(x) for x in data]
    if not isinstance(data, dict):
        return data
    out = {k: hide_money_and_customers(v) for k, v in data.items() if k not in HIDDEN_KEYS}
    if data.get("type") == "SALE" or data.get("ref_type") == "SALE":
        for k, v in (("note", ""), ("reference", ""), ("type", "DISPATCH"), ("type_label", "Dispatch"),
                     ("ref_type", "DISPATCH"), ("ref_id", None)):
            if k in out:
                out[k] = v
    return out
