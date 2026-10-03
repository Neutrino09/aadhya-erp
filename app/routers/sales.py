"""Sales API (simple sale entries for version 1)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..permissions import SALES
from ..database import get_db, get_write_db
from ..models import Sale
from ..schemas import SaleIn
from ..serializers import sale_out
from ..services import sales
from ..services.common import NotFound
from ._common import today

router = APIRouter(prefix="/api/sales", tags=["Sales"])


def _load(db: Session, sale_id: int) -> Sale:
    sale = db.execute(
        select(Sale).where(Sale.id == sale_id).options(selectinload(Sale.party), selectinload(Sale.part))
    ).scalar_one_or_none()
    if sale is None:
        raise NotFound("Sale not found")
    return sale


@router.get("", dependencies=[Depends(SALES)])
def list_sales(limit: int = Query(500, ge=1, le=5000), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Sale).options(selectinload(Sale.party), selectinload(Sale.part)).order_by(Sale.id.desc()).limit(limit)
    ).scalars()
    return [sale_out(s) for s in rows]


@router.post("", status_code=201, dependencies=[Depends(SALES)])
def create_sale(body: SaleIn, db: Session = Depends(get_write_db)):
    sale = sales.post_sale(
        db,
        doc_date=body.doc_date or today(),
        party_id=body.party_id,
        part_id=body.part_id,
        qty=body.qty,
        rate=body.rate,
        reference=body.reference,
        note=body.note,
    )
    db.commit()
    return sale_out(_load(db, sale.id))


@router.get("/{sale_id}", dependencies=[Depends(SALES)])
def get_sale(sale_id: int, db: Session = Depends(get_db)):
    return sale_out(_load(db, sale_id))
