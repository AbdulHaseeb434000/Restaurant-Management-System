"""Purchasing: purchase orders, goods received (GRN) and reorder suggestions.

Everything here works on a SQLAlchemy session and only flushes - the caller (an API router, a
script or an AI agent tool) decides when to commit. Role checks live in the routers. Validation
problems are raised as HTTPException(400/404) like the rest of the service layer.

Purchase order lifecycle:
    draft -> approved -> sent -> partially_received -> received
    draft / approved / sent (nothing received)  -> cancelled
    partially_received                           -> closed   (remaining quantity will not come)
Goods can be received against approved, sent and partially received orders.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import InventoryItem, Purchase, PurchaseItem, PurchaseOrder, PurchaseOrderItem, Supplier
from .schemas import POReceiveIn, PurchaseOrderIn
from .services import apply_purchase_cost, move_stock
from .utils import get_or_404, q2

ZERO = Decimal(0)

EDITABLE = ("draft",)
RECEIVABLE = ("approved", "sent", "partially_received")
OPEN_ON_ORDER = ("approved", "sent", "partially_received")  # counted as "on order" for reordering
CANCELLABLE = ("draft", "approved", "sent")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def lock_item(db: Session, item_id: int, require_active: bool = True) -> InventoryItem:
    item = db.scalars(select(InventoryItem).where(InventoryItem.id == item_id).with_for_update()).first()
    if not item:
        raise HTTPException(status_code=400, detail=f"Inventory item #{item_id} not found")
    if require_active and not item.is_active:
        raise HTTPException(status_code=400, detail=f"Inventory item '{item.name}' is inactive")
    return item


def _active_supplier(db: Session, supplier_id: int) -> Supplier:
    supplier = get_or_404(db, Supplier, supplier_id, "Supplier")
    if not supplier.is_active:
        raise HTTPException(status_code=400, detail="Supplier is inactive")
    return supplier


# --------------------------------------------------------------------------- goods received (GRN)

@dataclass
class ReceiptLine:
    item_id: int
    quantity: Decimal  # accepted into store stock (may be 0 when everything was rejected)
    unit_cost: Decimal
    po_item: PurchaseOrderItem | None = None
    expected_qty: Decimal | None = None
    rejected_qty: Decimal = ZERO
    reject_reason: str = ""


def record_purchase(
    db: Session,
    *,
    supplier: Supplier,
    purchase_date: date,
    lines: list[ReceiptLine],
    user_id: int | None,
    invoice_no: str = "",
    notes: str = "",
    paid_amount: Decimal = ZERO,
    purchase_order: PurchaseOrder | None = None,
) -> Purchase:
    """Create a GRN: accepted quantities enter store stock at weighted-average cost."""
    p = Purchase(
        purchase_no="TMP",
        supplier_id=supplier.id,
        purchase_date=purchase_date,
        invoice_no=invoice_no.strip(),
        notes=notes,
        status="received",
        created_by_id=user_id,
        purchase_order_id=purchase_order.id if purchase_order else None,
    )
    db.add(p)
    db.flush()
    p.purchase_no = f"PUR-{p.id:06d}"
    total = ZERO
    for line in lines:
        item = lock_item(db, line.item_id, require_active=purchase_order is None)
        qty = Decimal(line.quantity)
        line_total = q2(qty * line.unit_cost)
        total += line_total
        p.items.append(PurchaseItem(
            item_id=item.id, quantity=qty, unit_cost=line.unit_cost, line_total=line_total,
            po_item_id=line.po_item.id if line.po_item else None, expected_qty=line.expected_qty,
            rejected_qty=line.rejected_qty, reject_reason=line.reject_reason.strip()[:255],
        ))
        if qty > 0:
            apply_purchase_cost(item, qty, line.unit_cost)
            move_stock(
                db, item, "store", qty, "purchase", purchase_date,
                unit_cost=line.unit_cost, ref_type="purchase", ref_id=p.id, ref_no=p.purchase_no,
                notes=f"From {supplier.name}" + (f" ({purchase_order.po_no})" if purchase_order else ""),
                user_id=user_id,
            )
        if line.po_item is not None:
            line.po_item.received_qty = Decimal(line.po_item.received_qty or 0) + qty
            line.po_item.rejected_qty = Decimal(line.po_item.rejected_qty or 0) + Decimal(line.rejected_qty)
    p.total = q2(total)
    if paid_amount > p.total:
        raise HTTPException(status_code=400, detail="Paid amount cannot exceed purchase total")
    p.paid_amount = q2(paid_amount)
    db.flush()
    return p


def cancel_purchase(db: Session, p: Purchase, reason: str, user_id: int | None) -> Purchase:
    """Reverse a GRN: remove its stock and cost contribution, and reopen its PO quantities."""
    if p.status != "received":
        raise HTTPException(status_code=400, detail="Purchase is already cancelled")
    for line in p.items:
        item = lock_item(db, line.item_id, require_active=False)
        qty = Decimal(line.quantity)
        if qty > 0:
            on_hand = Decimal(item.store_qty) + Decimal(item.kitchen_qty)
            remaining = on_hand - qty
            if remaining > 0:
                item.avg_cost = max((on_hand * item.avg_cost - qty * line.unit_cost) / remaining, ZERO)
            move_stock(
                db, item, "store", -qty, "purchase_cancel", p.purchase_date,
                unit_cost=line.unit_cost, ref_type="purchase", ref_id=p.id, ref_no=p.purchase_no,
                notes=f"Cancelled: {reason}", user_id=user_id,
            )
        if line.po_item is not None:
            line.po_item.received_qty = max(Decimal(line.po_item.received_qty) - qty, ZERO)
            line.po_item.rejected_qty = max(Decimal(line.po_item.rejected_qty) - Decimal(line.rejected_qty or 0), ZERO)
    p.status = "cancelled"
    p.notes = (p.notes + f"\nCancelled: {reason}").strip()
    db.flush()
    if p.purchase_order is not None:
        refresh_po_status(p.purchase_order)
    return p


def line_flags(line: PurchaseItem) -> list[str]:
    """Receiving exceptions for a GRN line that was received against a PO line."""
    if line.po_item_id is None or line.po_item is None:
        return []
    flags = []
    accepted, rejected = Decimal(line.quantity), Decimal(line.rejected_qty or 0)
    if line.expected_qty is not None and accepted + rejected < Decimal(line.expected_qty):
        flags.append("short")
    if rejected > 0:
        flags.append("rejected")
    po_cost = Decimal(line.po_item.unit_cost)
    if Decimal(line.unit_cost) > po_cost:
        flags.append("price_up")
    elif Decimal(line.unit_cost) < po_cost:
        flags.append("price_down")
    return flags


# --------------------------------------------------------------------------- purchase orders

def remaining_qty(line: PurchaseOrderItem) -> Decimal:
    return max(Decimal(line.quantity) - Decimal(line.received_qty or 0), ZERO)


def _set_lines(db: Session, po: PurchaseOrder, data: PurchaseOrderIn) -> None:
    seen: set[int] = set()
    po.items.clear()
    db.flush()
    total = ZERO
    for line in data.items:
        if line.item_id in seen:
            raise HTTPException(status_code=400, detail="Each item can appear only once on a purchase order")
        seen.add(line.item_id)
        item = db.get(InventoryItem, line.item_id)
        if not item:
            raise HTTPException(status_code=400, detail=f"Inventory item #{line.item_id} not found")
        if not item.is_active:
            raise HTTPException(status_code=400, detail=f"Inventory item '{item.name}' is inactive")
        line_total = q2(line.quantity * line.unit_cost)
        total += line_total
        po.items.append(PurchaseOrderItem(
            item_id=item.id, quantity=line.quantity, unit_cost=line.unit_cost, line_total=line_total,
            received_qty=ZERO, rejected_qty=ZERO,
        ))
    po.total = q2(total)


def create_purchase_order(db: Session, data: PurchaseOrderIn, user_id: int | None) -> PurchaseOrder:
    """Raise a new purchase order as a draft. Nothing changes in stock."""
    supplier = _active_supplier(db, data.supplier_id)
    po = PurchaseOrder(
        po_no="TMP", supplier_id=supplier.id, order_date=data.order_date, expected_date=data.expected_date,
        status="draft", source=data.source, notes=data.notes, created_by_id=user_id,
    )
    db.add(po)
    db.flush()
    po.po_no = f"PO-{po.id:06d}"
    _set_lines(db, po, data)
    db.flush()
    return po


def update_purchase_order(db: Session, po: PurchaseOrder, data: PurchaseOrderIn) -> PurchaseOrder:
    if po.status not in EDITABLE:
        raise HTTPException(status_code=400, detail="Only draft purchase orders can be edited")
    supplier = _active_supplier(db, data.supplier_id)
    po.supplier_id = supplier.id
    po.order_date = data.order_date
    po.expected_date = data.expected_date
    po.notes = data.notes
    _set_lines(db, po, data)
    db.flush()
    return po


def approve_purchase_order(db: Session, po: PurchaseOrder, user_id: int | None) -> PurchaseOrder:
    if po.status != "draft":
        raise HTTPException(status_code=400, detail="Only draft purchase orders can be approved")
    if not po.items:
        raise HTTPException(status_code=400, detail="Purchase order has no lines")
    po.status = "approved"
    po.approved_by_id = user_id
    po.approved_at = _now()
    db.flush()
    return po


def mark_sent(db: Session, po: PurchaseOrder) -> PurchaseOrder:
    """Record that the PO was given to the supplier (printed / exported). Nothing is sent from the app."""
    if po.status not in ("approved", "sent"):
        raise HTTPException(status_code=400, detail="Only approved purchase orders can be marked as sent")
    po.status = "sent"
    po.sent_at = po.sent_at or _now()
    db.flush()
    return po


def cancel_purchase_order(db: Session, po: PurchaseOrder, reason: str) -> PurchaseOrder:
    if po.status not in CANCELLABLE or any(r.status == "received" for r in po.receipts):
        raise HTTPException(
            status_code=400,
            detail="Only purchase orders with nothing received can be cancelled; close it instead",
        )
    po.status = "cancelled"
    po.closed_at = _now()
    po.notes = (po.notes + f"\nCancelled: {reason}").strip()
    db.flush()
    return po


def close_purchase_order(db: Session, po: PurchaseOrder, reason: str) -> PurchaseOrder:
    """Short-close a partly received PO: the remaining quantity is no longer expected."""
    if po.status != "partially_received":
        raise HTTPException(status_code=400, detail="Only partly received purchase orders can be closed")
    po.status = "closed"
    po.closed_at = _now()
    po.notes = (po.notes + f"\nClosed short: {reason}").strip()
    db.flush()
    return po


def refresh_po_status(po: PurchaseOrder) -> None:
    """Derive the receiving status from line quantities and active receipts."""
    if po.status in ("draft", "closed", "cancelled"):
        return
    if po.items and all(remaining_qty(line) == 0 for line in po.items):
        po.status = "received"
        po.closed_at = po.closed_at or _now()
        return
    po.closed_at = None
    if any(r.status == "received" for r in po.receipts):
        po.status = "partially_received"
    else:
        po.status = "sent" if po.sent_at else "approved"


def receive_purchase_order(db: Session, po: PurchaseOrder, data: POReceiveIn, user_id: int | None) -> Purchase:
    """Check goods in against a PO: creates a GRN, adds accepted stock, records rejections."""
    # lock the PO row so two people cannot receive the same quantity at once
    db.execute(select(PurchaseOrder.id).where(PurchaseOrder.id == po.id).with_for_update())
    db.refresh(po)
    if po.status not in RECEIVABLE:
        raise HTTPException(status_code=400, detail=f"Cannot receive goods on a {po.status.replace('_', ' ')} purchase order")
    by_id = {line.id: line for line in po.items}
    seen: set[int] = set()
    lines: list[ReceiptLine] = []
    for rl in data.items:
        po_line = by_id.get(rl.po_item_id)
        if po_line is None:
            raise HTTPException(status_code=400, detail=f"Line #{rl.po_item_id} is not on {po.po_no}")
        if rl.po_item_id in seen:
            raise HTTPException(status_code=400, detail="Each purchase order line can appear only once")
        seen.add(rl.po_item_id)
        if rl.accepted_qty == 0 and rl.rejected_qty == 0:
            continue
        open_qty = remaining_qty(po_line)
        if rl.accepted_qty > open_qty:
            name = po_line.item.name if po_line.item else f"#{po_line.item_id}"
            raise HTTPException(
                status_code=400,
                detail=f"'{name}': accepting {rl.accepted_qty.normalize():f} but only {open_qty.normalize():f} is still on order",
            )
        lines.append(ReceiptLine(
            item_id=po_line.item_id, quantity=rl.accepted_qty,
            unit_cost=rl.unit_cost if rl.unit_cost is not None else Decimal(po_line.unit_cost),
            po_item=po_line, expected_qty=open_qty, rejected_qty=rl.rejected_qty, reject_reason=rl.reject_reason,
        ))
    if not lines:
        raise HTTPException(status_code=400, detail="Enter an accepted or rejected quantity on at least one line")
    grn = record_purchase(
        db, supplier=po.supplier, purchase_date=data.received_date, lines=lines, user_id=user_id,
        invoice_no=data.invoice_no, notes=data.notes, paid_amount=data.paid_amount, purchase_order=po,
    )
    db.refresh(po, ["receipts"])
    refresh_po_status(po)
    db.flush()
    return grn


# --------------------------------------------------------------------------- reordering

def on_order_quantities(db: Session, item_ids: list[int] | None = None) -> dict[int, Decimal]:
    """Quantity per item still to arrive on approved / sent / partly received purchase orders."""
    open_qty = func.greatest(PurchaseOrderItem.quantity - PurchaseOrderItem.received_qty, 0)
    stmt = (
        select(PurchaseOrderItem.item_id, func.sum(open_qty))
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
        .where(PurchaseOrder.status.in_(OPEN_ON_ORDER))
        .group_by(PurchaseOrderItem.item_id)
    )
    if item_ids is not None:
        stmt = stmt.where(PurchaseOrderItem.item_id.in_(item_ids))
    return {item_id: Decimal(qty or 0) for item_id, qty in db.execute(stmt)}


def suggested_order_qty(store_qty: Decimal, reorder_level: Decimal, on_order: Decimal) -> Decimal:
    """Bring store stock up to twice the reorder level, counting what is already on order."""
    return max(Decimal(reorder_level) * 2 - Decimal(store_qty) - Decimal(on_order), ZERO)


def reorder_suggestions(db: Session) -> list[dict]:
    """Active items at or below their reorder level, with a suggested order quantity."""
    items = db.scalars(
        select(InventoryItem)
        .where(InventoryItem.is_active.is_(True), InventoryItem.reorder_level > 0,
               InventoryItem.store_qty <= InventoryItem.reorder_level)
        .order_by(InventoryItem.name)
    ).all()
    if not items:
        return []
    ids = [i.id for i in items]
    on_order = on_order_quantities(db, ids)
    last_supplier: dict[int, tuple[int, str]] = {}
    rows = db.execute(
        select(PurchaseItem.item_id, Supplier.id, Supplier.name)
        .join(Purchase, Purchase.id == PurchaseItem.purchase_id)
        .join(Supplier, Supplier.id == Purchase.supplier_id)
        .where(PurchaseItem.item_id.in_(ids), Purchase.status == "received", PurchaseItem.quantity > 0)
        .order_by(Purchase.purchase_date.desc(), Purchase.id.desc())
    )
    for item_id, sup_id, sup_name in rows:
        last_supplier.setdefault(item_id, (sup_id, sup_name))
    result = []
    for i in items:
        ordered = on_order.get(i.id, ZERO)
        suggested = suggested_order_qty(i.store_qty, i.reorder_level, ordered)
        sup = last_supplier.get(i.id)
        result.append({
            "item_id": i.id, "item_name": i.name, "unit_name": i.unit.abbreviation if i.unit else "",
            "store_qty": i.store_qty, "kitchen_qty": i.kitchen_qty, "reorder_level": i.reorder_level,
            "on_order": ordered, "suggested_qty": suggested,
            "last_purchase_price": i.last_purchase_price,
            "est_cost": q2(suggested * Decimal(i.last_purchase_price or 0)),
            "last_supplier_id": sup[0] if sup else None, "last_supplier_name": sup[1] if sup else None,
        })
    return result
