"""Part Master and Party Master rules (create, update, status, delete, in-use checks)."""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import exists, select, union
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import (
    ACTIVE,
    Inventory,
    Item,
    ItemLine,
    Part,
    Party,
    ProductionLine,
    ProductionOrder,
    Sale,
    StockTransaction,
)
from .common import Conflict, Invalid, NotFound, dec, key_of
from .fields import clean_extra
from .party_rules import DETAIL_FIELDS, clean_details
from .reorder import clean_lead_days, clean_source

PARTY_TYPES = ["Customer", "Supplier", "Customer & Supplier", "Job Worker", "Other"]
DEFAULT_UNITS = ["Nos", "Kg", "Mtr", "Sqft", "Sqm", "Ltr", "Set", "Pair", "Roll", "Sheet", "Box", "Pkt"]
DEFAULT_CATEGORIES = [
    "Finished Good", "Aluminium", "ABS Part", "Plastic Moulded", "Sheet Metal", "Plywood", "FRP",
    "Fabric", "Hardware", "Electrical", "Consumable", "Packing",
]


# ---------- parts ----------

def used_part_ids(db: Session) -> set[int]:
    stmt = union(
        select(ItemLine.part_id),
        select(Item.part_id),
        select(StockTransaction.part_id),
        select(ProductionLine.part_id),
        select(ProductionOrder.part_id),
        select(Sale.part_id),
    )
    return {row[0] for row in db.execute(stmt)}


def part_in_use(db: Session, part_id: int) -> bool:
    checks = [
        exists().where(ItemLine.part_id == part_id),
        exists().where(Item.part_id == part_id),
        exists().where(StockTransaction.part_id == part_id),
        exists().where(ProductionLine.part_id == part_id),
        exists().where(Sale.part_id == part_id),
    ]
    return any(db.execute(select(check)).scalar() for check in checks)


def get_part(db: Session, part_id: int) -> Part:
    part = db.get(Part, part_id)
    if part is None:
        raise NotFound("Part not found")
    return part


def find_part_by_no(db: Session, part_no: str) -> Part | None:
    return db.execute(select(Part).where(Part.part_no_key == key_of(part_no))).scalar_one_or_none()


def _check_part_no_free(db: Session, part_no: str, exclude_id: int | None = None) -> None:
    existing = find_part_by_no(db, part_no)
    if existing is not None and existing.id != exclude_id:
        raise Conflict(f"Part No. {existing.part_no} is already used by '{existing.part_name}'")


def create_part(
    db: Session,
    *,
    part_no: str,
    part_name: str,
    unit: str,
    category: str = "",
    description: str = "",
    status: str = ACTIVE,
    extra: dict[str, Any] | None = None,
    source: str | None = "",
    lead_days: int | None = None,
) -> Part:
    _check_part_no_free(db, part_no)
    part = Part(
        part_no=part_no,
        part_no_key=key_of(part_no),
        part_name=part_name,
        description=description or "",
        category=category or "",
        unit=unit,
        status=status,
        extra=clean_extra(db, "part", extra),
        source=clean_source(source),
        lead_days=clean_lead_days(lead_days),
    )
    part.inventory = Inventory(
        qty_on_hand=Decimal("0"), min_level=Decimal("0"), critical_level=Decimal("0"), rate=Decimal("0")
    )
    db.add(part)
    try:
        db.flush()
    except IntegrityError as exc:  # two people saving the same Part No. at once
        db.rollback()
        raise Conflict(f"Part No. {part_no} already exists") from exc
    return part


def update_part(db: Session, part: Part, data: dict[str, Any]) -> Part:
    if "part_no" in data and key_of(data["part_no"]) != part.part_no_key:
        _check_part_no_free(db, data["part_no"], exclude_id=part.id)
        part.part_no = data["part_no"]
        part.part_no_key = key_of(data["part_no"])
    if "unit" in data and data["unit"] != part.unit:
        has_moves = db.execute(select(exists().where(StockTransaction.part_id == part.id))).scalar()
        on_hand = dec(part.inventory.qty_on_hand) if part.inventory else Decimal("0")
        if has_moves or on_hand != 0:
            raise Invalid(
                f"The unit of {part.part_no} can't change after stock has been posted. "
                "Create a new part instead."
            )
        part.unit = data["unit"]
    for field in ("part_name", "description", "category", "status"):
        if field in data:
            setattr(part, field, data[field])
    if "extra" in data:
        part.extra = clean_extra(db, "part", data["extra"], part.extra)
    if "source" in data:
        part.source = clean_source(data["source"])
    if "lead_days" in data:
        part.lead_days = clean_lead_days(data["lead_days"])
    db.flush()
    return part


def delete_part(db: Session, part: Part) -> None:
    if part_in_use(db, part.id):
        raise Conflict(f"{part.part_no} has been used, so it can't be deleted. Set it to Inactive instead.")
    db.delete(part)
    db.flush()


# ---------- parties ----------

def get_party(db: Session, party_id: int) -> Party:
    party = db.get(Party, party_id)
    if party is None:
        raise NotFound("Party not found")
    return party


def used_party_ids(db: Session) -> set[int]:
    return {row[0] for row in db.execute(select(Sale.party_id).distinct())}


def find_party_by_code(db: Session, code: str) -> Party | None:
    return db.execute(select(Party).where(Party.party_code_key == key_of(code))).scalar_one_or_none()


def _check_party_code_free(db: Session, code: str, exclude_id: int | None = None) -> None:
    existing = find_party_by_code(db, code)
    if existing is not None and existing.id != exclude_id:
        raise Conflict(f"Party Code {existing.party_code} is already used by '{existing.party_name}'")


def party_details(party: Party | None) -> dict[str, Any]:
    """The stored GST, address, payment and bank fields of a party (empty for a new one)."""
    return {f: getattr(party, f) for f in DETAIL_FIELDS} if party is not None else {}


def _check_gstin_free(db: Session, gstin: str, exclude_id: int | None = None) -> None:
    if not gstin:
        return
    other = db.execute(select(Party).where(Party.gstin == gstin)).scalars().first()
    if other is not None and other.id != exclude_id:
        raise Conflict(f"GSTIN {gstin} is already used by {other.party_code} · {other.party_name}. "
                       "One party can be both customer and supplier: set its type to Customer & Supplier")


def create_party(db: Session, data: dict[str, Any]) -> Party:
    _check_party_code_free(db, data["party_code"])
    details = clean_details({f: data[f] for f in DETAIL_FIELDS if f in data})
    _check_gstin_free(db, details.get("gstin", ""))
    party = Party(
        party_code=data["party_code"],
        party_code_key=key_of(data["party_code"]),
        party_name=data["party_name"],
        party_type=data["party_type"],
        contact_person=data.get("contact_person", ""),
        phone=data.get("phone", ""),
        email=data.get("email", ""),
        status=data.get("status", ACTIVE),
        extra=clean_extra(db, "party", data.get("extra")),
        **{f: v for f, v in details.items() if v is not None},
    )
    db.add(party)
    try:
        db.flush()
    except IntegrityError as exc:  # two people saving the same Party Code or GSTIN at once; the caller undoes it
        raise Conflict("This Party Code or GSTIN is already used by another party") from exc
    return party


def update_party(db: Session, party: Party, data: dict[str, Any]) -> Party:
    if "party_code" in data and key_of(data["party_code"]) != party.party_code_key:
        _check_party_code_free(db, data["party_code"], exclude_id=party.id)
        party.party_code = data["party_code"]
        party.party_code_key = key_of(data["party_code"])
    for field in ("party_name", "party_type", "contact_person", "phone", "email", "status"):
        if field in data:
            setattr(party, field, data[field])
    if "extra" in data:
        party.extra = clean_extra(db, "party", data["extra"], party.extra)
    given = {f: data[f] for f in DETAIL_FIELDS if f in data}
    if given:
        details = clean_details(given, party_details(party))
        _check_gstin_free(db, details.get("gstin", party.gstin), exclude_id=party.id)
        for field, value in details.items():
            setattr(party, field, value)
    try:
        db.flush()
    except IntegrityError as exc:  # two people saving the same GSTIN at once; the caller undoes it
        raise Conflict("This GSTIN is already used by another party") from exc
    return party


def delete_party(db: Session, party: Party) -> None:
    if db.execute(select(exists().where(Sale.party_id == party.id))).scalar():
        raise Conflict(f"{party.party_code} has sales recorded, so it can't be deleted. Set it to Inactive instead.")
    db.delete(party)
    db.flush()
