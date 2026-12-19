"""Printing receipts and shift reports on the network receipt printer set up in the device manager.

The till calls these instead of opening the browser print dialog. When there is no network receipt
printer, or it can't be reached, the answer says so (printed=false) and the till falls back to the
browser print page, so a customer always gets a receipt.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import audit, shifts
from .. import devices as svc
from ..database import get_db
from ..models import Order, OrderItem, User
from ..security import get_current_user, has_perm
from ..utils import get_app_settings
from .shifts import _is_manager, _visible, till_user

router = APIRouter(prefix="/api", tags=["printing"])


class PrinterInfo(BaseModel):
    available: bool
    device_id: int | None = None
    name: str = ""
    paper_width: int = 80


class PrintIn(BaseModel):
    # print on this receipt printer instead of the default (first active network one by name)
    device_id: int | None = None
    # receipts only: open the cash drawer wired to the printer (only for a paid order with cash in it)
    open_drawer: bool = False


class PrintOut(BaseModel):
    printed: bool
    # "" when printed; "no_printer" when no network receipt printer is set up; "error" when it failed
    reason: str = ""
    error: str = ""
    device_id: int | None = None
    device_name: str = ""
    drawer_opened: bool = False


def _printer(db: Session, device_id: int | None):
    d = svc.receipt_printer(db, device_id)
    if d is None and device_id is not None:
        raise HTTPException(status_code=404, detail="That receipt printer was not found, is switched off or has no IP address")
    return d


NO_PRINTER = PrintOut(printed=False, reason="no_printer", error="No network receipt printer is set up")


@router.get("/printing/receipt-printer", response_model=PrinterInfo)
def default_receipt_printer(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Which network receipt printer the till would print on (available=false: use the browser)."""
    d = svc.receipt_printer(db)
    if d is None:
        return PrinterInfo(available=False)
    return PrinterInfo(available=True, device_id=d.id, name=d.name, paper_width=d.paper_width)


@router.post("/orders/{order_id}/print-receipt", response_model=PrintOut)
def print_receipt(order_id: int, data: PrintIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    order = db.scalar(
        select(Order).where(Order.id == order_id).options(
            selectinload(Order.items).selectinload(OrderItem.modifiers), selectinload(Order.payments),
            selectinload(Order.table), selectinload(Order.created_by),
        )
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status == "cancelled":
        raise HTTPException(status_code=400, detail="This order was cancelled, so there is no receipt to print")
    d = _printer(db, data.device_id)
    if d is None:
        return NO_PRINTER
    # The drawer opens only when the till asks (right after taking payment), the printer is set to open it,
    # the order is paid with some cash, and the user may take payments. Reprints never open it.
    drawer = (
        data.open_drawer and d.open_drawer and order.status == "completed"
        and any(p.method == "cash" for p in order.payments) and has_perm(user, "orders.payment")
    )
    settings = get_app_settings(db)
    err = svc.print_on(d, svc.receipt_bytes(order, settings, d.paper_width), d.copies, svc.DRAWER if drawer else b"")
    opened = drawer and not err
    if opened:
        audit.record(db, user, "drawer.open", entity_type="order", entity_id=order.id,
                     summary=f"Cash drawer opened with the receipt for {order.order_no} on {d.name}")
    db.commit()
    return PrintOut(printed=not err, reason="error" if err else "", error=err, device_id=d.id,
                    device_name=d.name, drawer_opened=opened)


@router.post("/shifts/{shift_id}/print", response_model=PrintOut)
def print_shift(shift_id: int, data: PrintIn, db: Session = Depends(get_db), user: User = Depends(till_user)):
    """Print the X report (open shift) or Z report (closed shift) on the receipt printer."""
    shift = shifts.get_shift(db, shift_id)
    _visible(shift, user)
    d = _printer(db, data.device_id)
    if d is None:
        return NO_PRINTER
    settings = get_app_settings(db)
    # same rule as the shift screen: with blind close, a cashier doesn't see expected cash on an open shift
    hide = shift.status == "open" and shift.user_id == user.id and not _is_manager(user) and bool(settings.blind_close)
    summary = shifts.shift_summary(db, shift, hide_expected=hide)
    err = svc.print_on(d, svc.shift_report_bytes(summary, settings, d.paper_width))
    db.commit()
    return PrintOut(printed=not err, reason="error" if err else "", error=err, device_id=d.id, device_name=d.name)
