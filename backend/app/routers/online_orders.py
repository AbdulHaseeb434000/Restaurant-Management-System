"""Online Orders screen: orders customers placed by web chat or WhatsApp, waiting for staff.

Accepting creates the real order through the POS's own rules (orders.build_order: menu checks, modifiers,
delivery fee, customer record) and sends it to the kitchen. Rejecting needs a reason, which the customer
sees. Both are in the audit log. Permission: online_orders.manage (managers and cashiers by default).
"""

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import audit, devices, whatsapp
from .. import customer_agent as ca
from .. import online_orders as svc
from ..database import get_db
from ..models import User
from ..online_models import OnlineOrder
from ..schemas import OrderCreate, OrderItemIn
from ..security import require_permission
from ..utils import get_app_settings
from .orders import _finish, build_order

router = APIRouter(prefix="/api/online-orders", tags=["online orders"])

PERMISSION = "online_orders.manage"
_user = require_permission(PERMISSION)


def online_out(o: OnlineOrder) -> dict:
    return {
        "id": o.id, "ref": o.ref, "channel": o.channel, "status": o.status, "order_type": o.order_type,
        "customer_name": o.customer_name, "customer_phone": o.customer_phone, "delivery_address": o.delivery_address,
        "notes": o.notes, "lines": o.line_list(), "subtotal": float(o.subtotal), "tax_amount": float(o.tax_amount),
        "delivery_fee": float(o.delivery_fee), "total": float(o.total), "order_id": o.order_id,
        "order_no": o.order.order_no if o.order else None, "reject_reason": o.reject_reason,
        "decided_by": o.decided_by.full_name if o.decided_by else None,
        "decided_at": o.decided_at.isoformat() if o.decided_at else None, "created_at": o.created_at.isoformat(),
    }


@router.get("")
def list_online_orders(status: Literal["pending", "accepted", "rejected", "all"] = "pending",
                       limit: int = Query(default=50, ge=1, le=200),
                       db: Session = Depends(get_db), _: User = Depends(_user)):
    q = select(OnlineOrder)
    if status != "all":
        q = q.where(OnlineOrder.status == status)
    order = OnlineOrder.created_at.asc() if status == "pending" else OnlineOrder.created_at.desc()
    rows = db.scalars(q.order_by(order, OnlineOrder.id).limit(limit)).all()
    return [online_out(o) for o in rows]


@router.get("/summary")
def summary(db: Session = Depends(get_db), _: User = Depends(_user)):
    s = ca.online_settings(db)
    db.commit()
    pending = db.scalar(select(func.count(OnlineOrder.id)).where(OnlineOrder.status == "pending")) or 0
    return {"pending": pending, "enabled": s.enabled, "ai_configured": ca.configured(),
            "whatsapp_configured": whatsapp.configured()}


def _pending(db: Session, online_id: int) -> OnlineOrder:
    o = db.scalar(select(OnlineOrder).where(OnlineOrder.id == online_id).with_for_update())
    if o is None:
        raise HTTPException(status_code=404, detail="Online order not found")
    if o.status != "pending":
        raise HTTPException(status_code=409, detail=f"Online order {o.ref} was already {o.status}")
    return o


def _notify(background: BackgroundTasks, db: Session, o: OnlineOrder) -> None:
    if o.channel == "whatsapp" and o.reply_to and whatsapp.configured():
        background.add_task(whatsapp.send_text, o.reply_to,
                            svc.decision_message(o, get_app_settings(db).restaurant_name or "The restaurant"))


class AcceptIn(BaseModel):
    # the menu changed since the customer's quote: staff saw the new total and accept it anyway
    accept_new_total: bool = False


@router.post("/{online_id}/accept")
def accept(online_id: int, background: BackgroundTasks, body: AcceptIn | None = None,
           db: Session = Depends(get_db), user: User = Depends(_user)):
    body = body or AcceptIn()
    o = _pending(db, online_id)
    note = f"Online order {o.ref} ({'WhatsApp' if o.channel == 'whatsapp' else 'web chat'})"
    data = OrderCreate(
        order_type=o.order_type,
        customer_name=o.customer_name,
        customer_phone=o.customer_phone,
        delivery_address=o.delivery_address,
        notes=f"{note}. {o.notes}".strip() if o.notes else note,
        items=[OrderItemIn(menu_item_id=ln["menu_item_id"], quantity=ln["quantity"], notes=ln.get("notes", ""),
                           modifier_option_ids=ln.get("option_ids", [])) for ln in o.line_list()],
        send_to_kitchen=True,
    )
    order, kot = build_order(db, data, user)  # 400 if an item is sold out now: staff reject with a reason
    if order.total != o.total and not body.accept_new_total:
        currency = get_app_settings(db).currency or ""
        db.rollback()
        raise HTTPException(status_code=409, detail=(
            f"Prices changed since the customer was quoted: they agreed to {ca.fmt(currency, o.total)}, the menu now "
            f"comes to {ca.fmt(currency, order.total)}. Accept at the new total, or reject and tell them why."))
    o.status = "accepted"
    o.order_id = order.id
    o.decided_by_id = user.id
    o.decided_at = datetime.now(timezone.utc)
    audit.record(db, user, "online_order.accept", entity_type="online_order", entity_id=o.id,
                 summary=f"Accepted online order {o.ref} as {order.order_no} ({ca.fmt(get_app_settings(db).currency or '', order.total)})",
                 before={"status": "pending", "quoted_total": o.total},
                 after={"status": "accepted", "order_no": order.order_no, "total": order.total})
    _notify(background, db, o)
    out = _finish(db, order)
    devices.dispatch_kot(out.id, kot)
    db.expire_all()
    return {"online_order": online_out(db.get(OnlineOrder, online_id)), "order_id": out.id, "order_no": out.order_no}


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


@router.post("/{online_id}/reject")
def reject(online_id: int, body: RejectIn, background: BackgroundTasks,
           db: Session = Depends(get_db), user: User = Depends(_user)):
    reason = body.reason.strip()
    if len(reason) < 3:
        raise HTTPException(status_code=422, detail="Give the customer a reason")
    o = _pending(db, online_id)
    o.status = "rejected"
    o.reject_reason = reason
    o.decided_by_id = user.id
    o.decided_at = datetime.now(timezone.utc)
    audit.record(db, user, "online_order.reject", entity_type="online_order", entity_id=o.id,
                 summary=f"Rejected online order {o.ref}: {reason}", before={"status": "pending"},
                 after={"status": "rejected", "reason": reason})
    _notify(background, db, o)
    db.commit()
    db.refresh(o)
    return {"online_order": online_out(o)}
