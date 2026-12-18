"""Purchase orders API. Business rules live in app/purchasing.py; this module adds roles and serialisation.

Roles (admin always allowed):
  * view                      - manager, storekeeper, kitchen
  * create / edit drafts      - manager, storekeeper
  * approve                   - manager
  * mark sent / receive goods - manager, storekeeper
  * cancel                    - manager; storekeepers may cancel drafts only
  * close short               - manager
"""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from .. import audit, purchasing
from ..database import get_db
from ..models import InventoryItem, PurchaseOrder, PurchaseOrderItem, User
from ..schemas import (
    CancelIn,
    POReceiptOut,
    POReceiveIn,
    PurchaseOrderIn,
    PurchaseOrderLineOut,
    PurchaseOrderOut,
    PurchaseOut,
    ReorderSuggestionOut,
)
from ..security import has_perm, require_permission
from .inventory import get_purchase

router = APIRouter(prefix="/api/inventory/purchase-orders", tags=["purchase orders"])

po_reader = require_permission("purchase_orders.view", "purchase_orders.edit", "purchase_orders.approve")
po_writer = require_permission("purchase_orders.edit")
po_manager = require_permission("purchase_orders.approve")


def po_out(po: PurchaseOrder) -> PurchaseOrderOut:
    out = PurchaseOrderOut.model_validate(po)
    out.supplier_name = po.supplier.name
    out.supplier_phone = po.supplier.phone
    out.supplier_address = po.supplier.address
    out.created_by_name = po.created_by.full_name if po.created_by else None
    out.approved_by_name = po.approved_by.full_name if po.approved_by else None
    lines = []
    for line in po.items:
        lo = PurchaseOrderLineOut.model_validate(line)
        lo.item_name = line.item.name
        lo.unit_name = line.item.unit.abbreviation if line.item.unit else ""
        lo.remaining_qty = purchasing.remaining_qty(line)
        lines.append(lo)
    out.items = lines
    receipts = []
    received_value = Decimal(0)
    for r in po.receipts:
        ro = POReceiptOut.model_validate(r)
        ro.has_exceptions = any(purchasing.line_flags(line) for line in r.items)
        receipts.append(ro)
        if r.status == "received":
            received_value += Decimal(r.total)
    out.receipts = receipts
    out.received_value = received_value
    return out


def _po_query():
    return select(PurchaseOrder).options(
        joinedload(PurchaseOrder.supplier),
        joinedload(PurchaseOrder.created_by),
        joinedload(PurchaseOrder.approved_by),
        selectinload(PurchaseOrder.items).joinedload(PurchaseOrderItem.item).joinedload(InventoryItem.unit),
        selectinload(PurchaseOrder.receipts),
    )


def _load(db: Session, po_id: int) -> PurchaseOrder:
    po = db.scalars(_po_query().where(PurchaseOrder.id == po_id)).unique().first()
    if not po:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return po


def _fresh(db: Session, po_id: int) -> PurchaseOrderOut:
    db.expire_all()
    return po_out(_load(db, po_id))


@router.get("", response_model=list[PurchaseOrderOut])
def list_purchase_orders(
    date_from: date | None = None,
    date_to: date | None = None,
    supplier_id: int | None = None,
    status: str | None = None,
    open_only: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(po_reader),
):
    stmt = _po_query().order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc()).limit(500)
    if date_from:
        stmt = stmt.where(PurchaseOrder.order_date >= date_from)
    if date_to:
        stmt = stmt.where(PurchaseOrder.order_date <= date_to)
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    if status:
        stmt = stmt.where(PurchaseOrder.status == status)
    if open_only:
        stmt = stmt.where(PurchaseOrder.status.in_(("draft", *purchasing.RECEIVABLE)))
    return [po_out(po) for po in db.scalars(stmt).unique()]


@router.get("/reorder-suggestions", response_model=list[ReorderSuggestionOut])
def get_reorder_suggestions(db: Session = Depends(get_db), _: User = Depends(po_reader)):
    """Items at or below reorder level, net of what is already on order - the starting point for a PO."""
    return purchasing.reorder_suggestions(db)


@router.get("/{po_id}", response_model=PurchaseOrderOut)
def get_purchase_order(po_id: int, db: Session = Depends(get_db), _: User = Depends(po_reader)):
    return po_out(_load(db, po_id))


@router.post("", response_model=PurchaseOrderOut, status_code=201)
def create_purchase_order(data: PurchaseOrderIn, db: Session = Depends(get_db), user: User = Depends(po_writer)):
    po = purchasing.create_purchase_order(db, data, user.id)
    db.commit()
    return _fresh(db, po.id)


@router.put("/{po_id}", response_model=PurchaseOrderOut)
def update_purchase_order(po_id: int, data: PurchaseOrderIn, db: Session = Depends(get_db), _: User = Depends(po_writer)):
    purchasing.update_purchase_order(db, _load(db, po_id), data)
    db.commit()
    return _fresh(db, po_id)


@router.post("/{po_id}/approve", response_model=PurchaseOrderOut)
def approve_purchase_order(po_id: int, db: Session = Depends(get_db), user: User = Depends(po_manager)):
    po = _load(db, po_id)
    purchasing.approve_purchase_order(db, po, user.id)
    audit.record(db, user, "purchase_order.approve", entity_type="purchase_order", entity_id=po.id,
                 summary=f"Approved {po.po_no} ({po.total:,.2f})", after={"status": po.status, "total": po.total})
    db.commit()
    return _fresh(db, po_id)


@router.post("/{po_id}/send", response_model=PurchaseOrderOut)
def mark_purchase_order_sent(po_id: int, db: Session = Depends(get_db), _: User = Depends(po_writer)):
    """Mark as given to the supplier after printing / exporting. The app does not email anyone."""
    purchasing.mark_sent(db, _load(db, po_id))
    db.commit()
    return _fresh(db, po_id)


@router.post("/{po_id}/receive", response_model=PurchaseOut, status_code=201)
def receive_purchase_order(po_id: int, data: POReceiveIn, db: Session = Depends(get_db), user: User = Depends(po_writer)):
    grn = purchasing.receive_purchase_order(db, _load(db, po_id), data, user.id)
    db.commit()
    db.expire_all()
    return get_purchase(grn.id, db, user)


@router.post("/{po_id}/cancel", response_model=PurchaseOrderOut)
def cancel_purchase_order(po_id: int, data: CancelIn, db: Session = Depends(get_db), user: User = Depends(po_writer)):
    po = _load(db, po_id)
    if po.status != "draft" and not has_perm(user, "purchase_orders.approve"):
        raise HTTPException(status_code=403, detail="Only a manager can cancel an approved purchase order")
    was = po.status
    purchasing.cancel_purchase_order(db, po, data.reason)
    audit.record(db, user, "purchase_order.cancel", entity_type="purchase_order", entity_id=po.id,
                 summary=f"Cancelled {po.po_no} (was {was}). Reason: {data.reason}",
                 before={"status": was}, after={"status": po.status, "reason": data.reason})
    db.commit()
    return _fresh(db, po_id)


@router.post("/{po_id}/close", response_model=PurchaseOrderOut)
def close_purchase_order(po_id: int, data: CancelIn, db: Session = Depends(get_db), _: User = Depends(po_manager)):
    purchasing.close_purchase_order(db, _load(db, po_id), data.reason)
    db.commit()
    return _fresh(db, po_id)
