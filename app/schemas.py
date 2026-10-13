"""Request bodies (validated input). Responses are plain dicts built in the routers."""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-_./()+&#]*$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+()\-\s/]{6,24}$")

Status = Literal["Active", "Inactive"]


class _Model(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")


def _code(value: str, label: str) -> str:
    # `label` is added by the error handler, so messages here start with the verb.
    value = re.sub(r"\s+", " ", value or "").strip()
    if not value:
        raise ValueError("is required")
    if not CODE_RE.match(value):
        raise ValueError("can use letters, numbers, spaces and - _ . / ( ) + & #")
    return value


class PartIn(_Model):
    part_no: str = Field(max_length=60)
    part_name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    category: str = Field(min_length=1, max_length=80)
    unit: str = Field(min_length=1, max_length=20)
    status: Status = "Active"
    extra: dict[str, Any] = Field(default_factory=dict)
    # Left out of a request = unchanged; "" / null = cleared. Checked in services/reorder.py.
    source: Optional[str] = Field(default=None, max_length=40)
    lead_days: Optional[int] = Field(default=None, ge=0, le=365)

    @field_validator("part_no")
    @classmethod
    def _part_no(cls, v: str) -> str:
        return _code(v, "Part No.")


class PartyIn(_Model):
    party_code: str = Field(max_length=40)
    party_name: str = Field(min_length=1, max_length=200)
    party_type: str = Field(min_length=1, max_length=40)
    contact_person: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=160)
    status: Status = "Active"
    extra: dict[str, Any] = Field(default_factory=dict)
    # Details (GST, MSME, address, payment terms, bank). Left out of a request = unchanged; "" clears. Checked in
    # services/party_rules.py. The bank ones can be changed by the owner only (routers/parties.py).
    gstin: Optional[str] = Field(default=None, max_length=40)
    pan: Optional[str] = Field(default=None, max_length=40)
    state_code: Optional[str] = Field(default=None, max_length=60)
    msme_category: Optional[str] = Field(default=None, max_length=20)
    udyam_no: Optional[str] = Field(default=None, max_length=40)
    address: Optional[str] = Field(default=None, max_length=1000)
    city: Optional[str] = Field(default=None, max_length=200)
    pincode: Optional[str] = Field(default=None, max_length=20)
    payment_days: Optional[int] = Field(default=None, ge=0, le=365)
    payment_terms: Optional[str] = Field(default=None, max_length=400)
    bank_account_name: Optional[str] = Field(default=None, max_length=300)
    bank_name: Optional[str] = Field(default=None, max_length=300)
    bank_account_no: Optional[str] = Field(default=None, max_length=60)
    bank_ifsc: Optional[str] = Field(default=None, max_length=40)
    bank_branch: Optional[str] = Field(default=None, max_length=300)

    @field_validator("party_code")
    @classmethod
    def _party_code(cls, v: str) -> str:
        return _code(v, "Party Code")

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        if v and not EMAIL_RE.match(v):
            raise ValueError("doesn't look like an email address")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        if v and not PHONE_RE.match(v):
            raise ValueError("can use digits, spaces, + and - (6 to 24 characters)")
        return v


class StatusIn(_Model):
    status: Status


class ItemCreate(_Model):
    part_id: int
    notes: str = Field(default="", max_length=2000)


class ItemUpdate(_Model):
    notes: Optional[str] = Field(default=None, max_length=2000)
    status: Optional[Status] = None


class ItemLineIn(_Model):
    sr_no: Optional[int] = Field(default=None, ge=1, le=100000)
    part_id: int
    component_name: str = Field(default="", max_length=200)
    material: str = Field(default="", max_length=80)
    qty: float = Field(gt=0)
    rate: float = Field(default=0, ge=0)
    remark: str = Field(default="", max_length=2000)
    extra: dict[str, Any] = Field(default_factory=dict)


class ReceiptIn(_Model):
    part_id: int
    qty: float = Field(gt=0)
    rate: Optional[float] = Field(default=None, ge=0)
    doc_date: Optional[date] = None
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)


class AdjustIn(_Model):
    part_id: int
    counted_qty: float = Field(ge=0)
    reason: str = Field(min_length=1, max_length=200)
    doc_date: Optional[date] = None


class LevelsIn(_Model):
    min_level: Optional[float] = Field(default=None, ge=0)
    critical_level: Optional[float] = Field(default=None, ge=0)
    rate: Optional[float] = Field(default=None, ge=0)


class ProductionCheckIn(_Model):
    item_id: int
    qty: float = Field(gt=0)


class ProductionIn(ProductionCheckIn):
    doc_date: Optional[date] = None
    note: str = Field(default="", max_length=2000)


class SetLineIn(_Model):
    item_id: int
    qty: float = Field(gt=0)


class SetIn(_Model):
    code: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=200)
    notes: str = Field(default="", max_length=2000)
    lines: list[SetLineIn] = Field(min_length=1)
    monthly_plan: Optional[float] = Field(default=None, ge=0, le=1_000_000)  # left out = unchanged

    @field_validator("code")
    @classmethod
    def _set_code(cls, v: str) -> str:
        return _code(v, "Set code")


class SetCheckIn(_Model):
    count: float = Field(gt=0)


class SetRecordIn(SetCheckIn):
    doc_date: Optional[date] = None
    note: str = Field(default="", max_length=2000)


class SaleIn(_Model):
    doc_date: Optional[date] = None
    party_id: int
    part_id: int
    qty: float = Field(gt=0)
    rate: float = Field(ge=0)
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=2000)


class FieldIn(_Model):
    entity: Literal["part", "party", "item_line"]
    label: str = Field(min_length=1, max_length=80)
    type: Literal["text", "number", "date"] = "text"


class FieldUpdate(_Model):
    label: Optional[str] = Field(default=None, max_length=80)
    active: Optional[bool] = None
    sort_order: Optional[int] = None


FIELD_LABELS = {
    "code": "Set code",
    "name": "Set name",
    "count": "Number of sets",
    "lines": "Item list",
    "part_no": "Part No.",
    "part_name": "Part Name",
    "description": "Description",
    "category": "Category",
    "unit": "Unit",
    "status": "Status",
    "party_code": "Party Code",
    "party_name": "Party Name",
    "party_type": "Party Type",
    "contact_person": "Contact Person",
    "phone": "Phone Number",
    "email": "Email",
    "part_id": "Part",
    "party_id": "Party",
    "item_id": "Item",
    "sr_no": "Sr. No.",
    "component_name": "Component Name",
    "material": "Material",
    "qty": "Qty",
    "rate": "Rate",
    "remark": "Remark",
    "counted_qty": "Counted quantity",
    "reason": "Reason",
    "doc_date": "Date",
    "reference": "Reference",
    "min_level": "Low stock level",
    "critical_level": "Critical level",
    "source": "Source",
    "gstin": "GSTIN",
    "pan": "PAN",
    "state_code": "State",
    "msme_category": "MSME category",
    "udyam_no": "Udyam number",
    "pincode": "Pincode",
    "payment_days": "Payment days",
    "payment_terms": "Payment terms",
    "bank_account_name": "Account holder",
    "bank_name": "Bank name",
    "bank_account_no": "Bank account number",
    "bank_ifsc": "IFSC",
    "bank_branch": "Bank branch",
    "lead_days": "Delivery days",
    "monthly_plan": "Sets a month",
    "safety_days": "Safety days",
    "part_ids": "Part list",
    "label": "Column name",
    "type": "Column type",
    "username": "User name",
    "password": "Password",
    "full_name": "Full name",
    "role": "Role",
    "is_active": "Active",
    "current_password": "Current password",
    "new_password": "New password",
}


# ---------- logins and users ----------
# Passwords are never trimmed: a space at the start or end is part of the password.

class _Secret(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=False, extra="ignore")


class LoginIn(_Secret):
    username: str = Field(max_length=40)
    password: str = Field(max_length=128)


class PasswordChangeIn(_Secret):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class PasswordResetIn(_Secret):
    password: str = Field(max_length=128)


class UserIn(_Secret):
    username: str = Field(max_length=40)
    full_name: str = Field(max_length=120)
    role: Literal["owner", "floor", "accounts", "viewer"]
    password: str = Field(max_length=128)


class UserUpdate(_Model):
    full_name: str = Field(max_length=120)
    role: Literal["owner", "floor", "accounts", "viewer"]
    is_active: bool


# ---------- suggested stock levels (services/reorder.py) ----------

class ReorderSettingsIn(_Model):
    safety_days: int = Field(ge=0, le=365)


class ReorderApplyIn(_Model):
    part_ids: list[int] = Field(min_length=1, max_length=5000)

