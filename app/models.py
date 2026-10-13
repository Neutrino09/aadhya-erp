"""Relational data model.

Entities: parts, parties, items (+ item_lines), item_sets (+ item_set_lines),
inventory (+ stock_transactions), production_orders (+ production_lines), sales
and custom_fields.

Extending the schema:
* Business users add extra columns from the app ("Columns" button). Their
  values live in each record's `extra` JSON column, so no code change or
  migration is needed.
* Developers add real columns here and create an Alembic migration
  (see README, "Changing the database").
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

QTY = Numeric(18, 4)
MONEY = Numeric(18, 4)

ACTIVE = "Active"
INACTIVE = "Inactive"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Part(TimestampMixin, Base):
    """Anything that is stocked: components, raw material, consumables, finished goods."""

    __tablename__ = "parts"

    id: Mapped[int] = mapped_column(primary_key=True)
    part_no: Mapped[str] = mapped_column(String(60), nullable=False)
    # Upper-cased part_no; the unique index makes "ap10002" and "AP10002" the same part.
    part_no_key: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    part_name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    category: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default=ACTIVE)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # Where it comes from (one of services/reorder.SOURCES, "" = not set) and the days it takes to arrive
    # after ordering (None = not set). Not money: Floor sees them (Aadish, 6 Oct 2026).
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    lead_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    inventory: Mapped[Optional["Inventory"]] = relationship(
        back_populates="part", uselist=False, cascade="all, delete-orphan"
    )


class Party(TimestampMixin, Base):
    """Customers, suppliers and other business parties."""

    __tablename__ = "parties"
    # One GSTIN belongs to one party (a customer who is also a supplier is one party of type "Customer & Supplier").
    __table_args__ = (
        Index("uq_parties_gstin", "gstin", unique=True, postgresql_where=text("gstin <> ''"),
              sqlite_where=text("gstin <> ''")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    party_code: Mapped[str] = mapped_column(String(40), nullable=False)
    party_code_key: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    party_name: Mapped[str] = mapped_column(String(200), nullable=False)
    party_type: Mapped[str] = mapped_column(String(40), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default=ACTIVE)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # GST, MSME, address and payment terms (migration 0008). Formats are checked in services/party_rules.py.
    gstin: Mapped[str] = mapped_column(String(15), nullable=False, default="", server_default="")
    pan: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    state_code: Mapped[str] = mapped_column(String(2), nullable=False, default="", server_default="")
    msme_category: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    udyam_no: Mapped[str] = mapped_column(String(25), nullable=False, default="", server_default="")
    address: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    city: Mapped[str] = mapped_column(String(80), nullable=False, default="", server_default="")
    pincode: Mapped[str] = mapped_column(String(6), nullable=False, default="", server_default="")
    payment_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    payment_terms: Mapped[str] = mapped_column(String(200), nullable=False, default="", server_default="")
    # Bank details: only the owner changes them (routers/parties.py); the audit trail keeps only the last 4 digits.
    bank_account_name: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    bank_name: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    bank_account_no: Mapped[str] = mapped_column(String(18), nullable=False, default="", server_default="")
    bank_ifsc: Mapped[str] = mapped_column(String(11), nullable=False, default="", server_default="")
    bank_branch: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")


class Item(TimestampMixin, Base):
    """A producible item (e.g. AS-60110 Hatrack LH). Its master data is the component list."""

    __tablename__ = "items"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The item's own part: production adds to this part's stock, sales take from it.
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default=ACTIVE)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")

    part: Mapped[Part] = relationship()
    lines: Mapped[list["ItemLine"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        order_by="(ItemLine.sr_no, ItemLine.id)",
    )


class ItemLine(TimestampMixin, Base):
    """One row of the Bill of Material (once Item Master Data): a component and its quantity per item."""

    __tablename__ = "item_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), nullable=False, index=True)
    sr_no: Mapped[int] = mapped_column(Integer, nullable=False)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False, index=True)
    component_name: Mapped[str] = mapped_column(String(200), nullable=False)
    material: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    rate: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0"))
    remark: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default=ACTIVE)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    item: Mapped[Item] = relationship(back_populates="lines")
    part: Mapped[Part] = relationship()


class ItemSet(TimestampMixin, Base):
    """Items built together, e.g. one bus = 1 LH + 1 RH hatrack. Recording a set posts production of each item."""

    __tablename__ = "item_sets"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    code_key: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default=ACTIVE)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Sets planned a month (0 = no plan). Used for the suggested low and critical levels (services/reorder.py).
    monthly_plan: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal("0"))

    lines: Mapped[list["ItemSetLine"]] = relationship(
        back_populates="item_set", cascade="all, delete-orphan", order_by="ItemSetLine.id"
    )


class ItemSetLine(Base):
    """One item in a set and how many of it one set takes."""

    __tablename__ = "item_set_lines"
    __table_args__ = (UniqueConstraint("set_id", "item_id", name="uq_item_set_line_item"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    set_id: Mapped[int] = mapped_column(ForeignKey("item_sets.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), nullable=False, index=True)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)

    item_set: Mapped[ItemSet] = relationship(back_populates="lines")
    item: Mapped[Item] = relationship()


class Inventory(Base):
    """Current stock of one part (one row per part)."""

    __tablename__ = "inventory"

    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id", ondelete="CASCADE"), primary_key=True)
    qty_on_hand: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal("0"))
    min_level: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal("0"))  # "Low stock" level
    critical_level: Mapped[Decimal] = mapped_column(QTY, nullable=False, default=Decimal("0"))
    rate: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0"))  # valuation rate per unit
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    part: Mapped[Part] = relationship(back_populates="inventory")


class StockTransaction(Base):
    """Every change to stock, with the balance after it (the stock ledger)."""

    __tablename__ = "stock_transactions"
    __table_args__ = (Index("ix_stock_txn_part_id_id", "part_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    doc_date: Mapped[date] = mapped_column(Date, nullable=False)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False)
    txn_type: Mapped[str] = mapped_column(String(20), nullable=False)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)  # + into stock, - out of stock
    balance_after: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    rate: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    ref_type: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    ref_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reference: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")

    part: Mapped[Part] = relationship()


class ProductionOrder(Base):
    __tablename__ = "production_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The document number (PRD-000001). From doc_counters, in the same transaction: no gaps (migration 0006).
    doc_no: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    doc_date: Mapped[date] = mapped_column(Date, nullable=False)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), nullable=False, index=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="Posted")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Who recorded it, by name as it was then (migration 0009; empty for runs recorded before)
    recorded_by: Mapped[str] = mapped_column(String(120), nullable=False, default="", server_default="")
    # Filled when the run was posted with "Record a set": which set and how many sets
    set_id: Mapped[Optional[int]] = mapped_column(ForeignKey("item_sets.id"), nullable=True, index=True)
    set_count: Mapped[Optional[Decimal]] = mapped_column(QTY, nullable=True)

    item: Mapped[Item] = relationship()
    part: Mapped[Part] = relationship()
    item_set: Mapped[Optional[ItemSet]] = relationship()
    lines: Mapped[list["ProductionLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="ProductionLine.id"
    )

    @property
    def number(self) -> str:
        return f"PRD-{self.doc_no:06d}"


class ProductionLine(Base):
    """Snapshot of what one production consumed, per component."""

    __tablename__ = "production_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    production_id: Mapped[int] = mapped_column(
        ForeignKey("production_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False)
    qty_per: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    required_qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    available_before: Mapped[Decimal] = mapped_column(QTY, nullable=False)

    order: Mapped[ProductionOrder] = relationship(back_populates="lines")
    part: Mapped[Part] = relationship()


class Sale(Base):
    __tablename__ = "sales"

    id: Mapped[int] = mapped_column(primary_key=True)
    # The document number (SAL-000001). From doc_counters, in the same transaction: no gaps (migration 0006).
    doc_no: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    doc_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    party_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), nullable=False, index=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), nullable=False, index=True)
    qty: Mapped[Decimal] = mapped_column(QTY, nullable=False)
    rate: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    reference: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="Posted")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    party: Mapped[Party] = relationship()
    part: Mapped[Part] = relationship()

    @property
    def number(self) -> str:
        return f"SAL-{self.doc_no:06d}"


class CustomField(Base):
    """A column added from the app, for parts, parties or item master lines."""

    __tablename__ = "custom_fields"
    __table_args__ = (UniqueConstraint("entity", "field_key", name="uq_custom_field_entity_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(String(20), nullable=False)  # part | party | item_line
    field_key: Mapped[str] = mapped_column(String(60), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    field_type: Mapped[str] = mapped_column(String(10), nullable=False, default="text")  # text | number | date
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


# ---------- people and logins ----------

OWNER = "owner"
FLOOR = "floor"
ACCOUNTS = "accounts"
VIEWER = "viewer"
ROLES = (OWNER, FLOOR, ACCOUNTS, VIEWER)


class User(TimestampMixin, Base):
    """A person who logs in. Never deleted once used; switched off with is_active instead."""

    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('owner', 'floor', 'accounts', 'viewer')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(40), nullable=False)
    # Lower-cased username; the unique index makes "Ravi" and "ravi" the same login.
    username_key: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Set when the owner gives a temporary password; the person must choose their own before using the app.
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class UserSession(Base):
    """One logged-in browser. The cookie holds a random token; only its SHA-256 is stored here."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    user: Mapped[User] = relationship()


class LoginAttempt(Base):
    """Every login try: failures kept 7 days (wrong-password limit), good logins 30 days (known browsers)."""

    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_user_at", "username_key", "at"),
        Index("ix_login_attempts_ip_at", "ip", "at"),
        Index("ix_login_attempts_user_device", "username_key", "device_hash"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    username_key: Mapped[str] = mapped_column(String(40), nullable=False)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # SHA-256 of the browser's device cookie, so a browser that logged in before is recognised.
    device_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditEntry(Base):
    """Who did what, and when. Written in the same transaction as the change it describes.

    Never changed or deleted by the app: the database refuses UPDATE, DELETE and TRUNCATE on this table
    (triggers made by migration 0005), so a bug in the app can't rewrite it. Someone holding the
    database password (it owns the table) could still switch the triggers off; see docs/DECISIONS.md.
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_at", "at"),
        Index("ix_audit_log_user_at", "user_id", "at"),
        Index("ix_audit_log_area_at", "area", "at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Who: the login, plus its name and role at that moment (kept even if they change later).
    # No user for changes made on the server itself (python -m app.create_owner).
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id"), nullable=True)
    username: Mapped[str] = mapped_column(String(40), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    # What: area (stock, production, sale, part, party, item, set, user, login, settings) and action.
    area: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    entity_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")


class DocCounter(Base):
    """The last number used for each kind of document (PRD, SAL). Read with a row lock and raised in the
    same transaction as the document, so a failed save gives the number back: numbers have no gaps."""

    __tablename__ = "doc_counters"

    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AppSetting(Base):
    """One setting of the app, changed by the owner (e.g. reorder_safety_days)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
