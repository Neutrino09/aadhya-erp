"""Production Planning API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..permissions import PRODUCTION, PRODUCTION_READ
from .. import audit as trail
from ..audit import Audit, auditor
from ..database import get_db, get_write_db
from ..models import ProductionLine, ProductionOrder
from ..schemas import ProductionCheckIn, ProductionIn
from ..serializers import production_out
from ..services import production
from ..services.common import NotFound
from ._common import today

router = APIRouter(prefix="/api/production", tags=["Production Planning"])


def _load(db: Session, order_id: int) -> ProductionOrder:
    order = db.execute(
        select(ProductionOrder)
        .where(ProductionOrder.id == order_id)
        .options(
            selectinload(ProductionOrder.part),
            selectinload(ProductionOrder.item_set),
            selectinload(ProductionOrder.lines).selectinload(ProductionLine.part),
        )
    ).scalar_one_or_none()
    if order is None:
        raise NotFound("Production not found")
    return order


@router.post("/check", dependencies=[Depends(PRODUCTION)])
def check(body: ProductionCheckIn, db: Session = Depends(get_db)):
    return production.requirements(db, body.item_id, body.qty)


@router.post("", status_code=201, dependencies=[Depends(PRODUCTION)])
def post(body: ProductionIn, audit: Audit = Depends(auditor), db: Session = Depends(get_write_db)):
    doc_date = body.doc_date or today()
    order = production.post_production(db, item_id=body.item_id, qty=body.qty, doc_date=doc_date, note=body.note)
    audit.log(db, "production.item", f"Recorded {order.number}: {trail.qty(order.qty)} × {order.part.part_no} "
              f"for {doc_date.isoformat()}", entity_id=order.id,
              details={"number": order.number, "part_no": order.part.part_no, "qty": order.qty,
                       "doc_date": doc_date, "note": body.note})
    db.commit()
    return production_out(_load(db, order.id), with_lines=True)


@router.get("", dependencies=[Depends(PRODUCTION_READ)])
def history(limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db)):
    orders = db.execute(
        select(ProductionOrder)
        .options(selectinload(ProductionOrder.part), selectinload(ProductionOrder.item_set), selectinload(ProductionOrder.lines))
        .order_by(ProductionOrder.id.desc())
        .limit(limit)
    ).scalars()
    return [production_out(o) for o in orders]


@router.get("/{order_id}", dependencies=[Depends(PRODUCTION_READ)])
def detail(order_id: int, db: Session = Depends(get_db)):
    return production_out(_load(db, order_id), with_lines=True)
