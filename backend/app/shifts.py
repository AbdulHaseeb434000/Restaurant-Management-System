"""Cash shifts (till sessions): open with a float, move cash in and out, close with a count.

Everything here works on a SQLAlchemy session and only flushes - the caller (an API router, a
script or an AI agent tool) decides when to commit. Role checks live in the routers. Validation
problems are raised as HTTPException(400/404) like the rest of the service layer.

How a shift works:
    * A cashier opens a shift with the cash float in the drawer. One open shift per user.
    * Every payment that user takes is linked to their open shift (payments.shift_id).
    * Cash put in (pay_in), paid out (pay_out) or moved to the safe (drop) is recorded with a reason.
    * At close the cashier counts the drawer. Expected cash is
          float + cash payments + pay-ins - pay-outs - drops - cash refunds
      and variance = counted - expected (positive = over, negative = short).
    * At close every figure is frozen on the shift row, so a later change (a reopened order or a
      removed payment) cannot change a closed shift. A cash payment removed after its shift closed
      is recorded as a cash refund in the remover's own open shift instead.
    * A manager then reviews the closed shift (status "reviewed"). Nobody reviews their own shift
      except an admin.

Status: open -> closed -> reviewed
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import AppSetting, CashMovement, CashShift, Expense, ExpenseCategory, Order, OrderItem, Payment, User
from .utils import get_or_404, q2, today

ZERO = Decimal(0)
MOVEMENT_TYPES = ("pay_in", "pay_out", "drop", "refund")
CASH_OUT_TYPES = ("pay_out", "drop", "refund")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- lookups

def current_shift(db: Session, user_id: int, lock: bool = False) -> CashShift | None:
    """The user's open shift, if any."""
    stmt = select(CashShift).where(CashShift.user_id == user_id, CashShift.status == "open")
    if lock:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def get_shift(db: Session, shift_id: int, lock: bool = False) -> CashShift:
    stmt = select(CashShift).where(CashShift.id == shift_id)
    if lock:
        stmt = stmt.with_for_update()
    shift = db.scalars(stmt).first()
    if not shift:
        raise HTTPException(status_code=404, detail="Shift not found")
    return shift


def _require_open(shift: CashShift) -> None:
    if shift.status != "open":
        raise HTTPException(status_code=400, detail=f"Shift {shift.shift_no} is {shift.status}")


# --------------------------------------------------------------------------- figures

@dataclass
class ShiftFigures:
    opening_float: Decimal = ZERO
    cash_sales: Decimal = ZERO
    card_sales: Decimal = ZERO
    online_sales: Decimal = ZERO
    pay_ins: Decimal = ZERO
    pay_outs: Decimal = ZERO
    drops: Decimal = ZERO
    cash_refunds: Decimal = ZERO
    payment_count: int = 0
    order_count: int = 0
    discount_total: Decimal = ZERO
    void_count: int = 0
    void_value: Decimal = ZERO
    extra: dict = field(default_factory=dict)

    @property
    def expected_cash(self) -> Decimal:
        return q2(
            self.opening_float + self.cash_sales + self.pay_ins - self.pay_outs - self.drops - self.cash_refunds
        )

    @property
    def total_sales(self) -> Decimal:
        return q2(self.cash_sales + self.card_sales + self.online_sales)


FROZEN_FIELDS = (
    "cash_sales", "card_sales", "online_sales", "pay_ins", "pay_outs", "drops", "cash_refunds",
    "payment_count", "order_count", "discount_total", "void_count", "void_value",
)


def live_figures(db: Session, shift: CashShift) -> ShiftFigures:
    """Work the shift's figures out from its payments and cash movements."""
    f = ShiftFigures(opening_float=Decimal(shift.opening_float or 0))
    for method, count, total in db.execute(
        select(Payment.method, func.count(Payment.id), func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.shift_id == shift.id)
        .group_by(Payment.method)
    ):
        f.payment_count += count
        if method == "cash":
            f.cash_sales = q2(total)
        elif method == "card":
            f.card_sales = q2(total)
        elif method == "online":
            f.online_sales = q2(total)
    for mtype, total in db.execute(
        select(CashMovement.movement_type, func.coalesce(func.sum(CashMovement.amount), 0))
        .where(CashMovement.shift_id == shift.id)
        .group_by(CashMovement.movement_type)
    ):
        attr = {"pay_in": "pay_ins", "pay_out": "pay_outs", "drop": "drops", "refund": "cash_refunds"}.get(mtype)
        if attr:
            setattr(f, attr, q2(total))
    # orders that took money in this shift
    order_ids = select(Payment.order_id).where(Payment.shift_id == shift.id).distinct().scalar_subquery()
    count, discounts = db.execute(
        select(func.count(Order.id), func.coalesce(func.sum(Order.discount_amount), 0)).where(Order.id.in_(order_ids))
    ).one()
    f.order_count = count
    f.discount_total = q2(discounts)
    vcount, vvalue = db.execute(
        select(func.count(OrderItem.id), func.coalesce(func.sum(OrderItem.line_total), 0))
        .where(OrderItem.order_id.in_(order_ids), OrderItem.status == "cancelled")
    ).one()
    f.void_count = vcount
    f.void_value = q2(vvalue)
    return f


def figures(db: Session, shift: CashShift) -> ShiftFigures:
    """Live figures for an open shift, the frozen ones for a closed / reviewed shift."""
    if shift.status == "open":
        return live_figures(db, shift)
    f = ShiftFigures(opening_float=Decimal(shift.opening_float or 0))
    for name in FROZEN_FIELDS:
        setattr(f, name, getattr(shift, name))
    return f


# --------------------------------------------------------------------------- open

def open_shift(db: Session, user: User, opening_float: Decimal = ZERO, notes: str = "") -> CashShift:
    from .timeclock import check_can_open_till  # with "require clock-in for till" on, clock in first
    from .utils import get_app_settings

    if current_shift(db, user.id):
        raise HTTPException(status_code=400, detail="You already have an open shift. Close it before opening a new one.")
    check_can_open_till(db, user, get_app_settings(db))
    shift = CashShift(
        shift_no="TMP",
        user_id=user.id,
        status="open",
        opening_float=q2(opening_float),
        opening_notes=notes.strip(),
        opened_at=_now(),
        denominations="",
        closing_notes="",
        review_notes="",
        over_tolerance=False,
        cash_sales=ZERO, card_sales=ZERO, online_sales=ZERO, pay_ins=ZERO, pay_outs=ZERO, drops=ZERO,
        cash_refunds=ZERO, payment_count=0, order_count=0, discount_total=ZERO, void_count=0, void_value=ZERO,
    )
    db.add(shift)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:  # two opens at the same moment hit the one-open-shift index
        raise HTTPException(status_code=400, detail="You already have an open shift. Close it before opening a new one.")
    shift.shift_no = f"SH-{shift.id:06d}"
    db.flush()
    return shift


# --------------------------------------------------------------------------- cash in / out

def add_movement(
    db: Session,
    shift: CashShift,
    movement_type: str,
    amount: Decimal,
    reason: str,
    user_id: int | None,
    *,
    expense_category_id: int | None = None,
    order: Order | None = None,
) -> CashMovement:
    """Record cash put into or taken out of an open shift's drawer.

    Pay-outs, drops and refunds cannot take out more cash than the drawer should hold.
    A pay-out with an expense category is also recorded as a cash expense.
    """
    _require_open(shift)
    if movement_type not in MOVEMENT_TYPES:
        raise HTTPException(status_code=400, detail=f"Unknown cash movement type '{movement_type}'")
    amount = q2(amount)
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be more than zero")
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Give a reason for the cash movement")
    if movement_type in CASH_OUT_TYPES:
        available = live_figures(db, shift).expected_cash
        if amount > available:
            raise HTTPException(
                status_code=400,
                detail=f"The drawer of {shift.shift_no} should only hold {available}. Cannot take out {amount}.",
            )
    expense_id = None
    if expense_category_id is not None:
        if movement_type != "pay_out":
            raise HTTPException(status_code=400, detail="Only pay-outs can be recorded as an expense")
        cat = get_or_404(db, ExpenseCategory, expense_category_id, "Expense category")
        expense = Expense(
            expense_date=today(), category_id=cat.id, amount=amount, paid_to="", payment_method="cash",
            notes=f"Paid from till ({shift.shift_no}): {reason}", created_by_id=user_id,
        )
        db.add(expense)
        db.flush()
        expense_id = expense.id
    mv = CashMovement(
        shift_id=shift.id,
        movement_type=movement_type,
        amount=amount,
        reason=reason[:255],
        order_id=order.id if order else None,
        ref_no=order.order_no if order else "",
        expense_id=expense_id,
        created_by_id=user_id,
    )
    db.add(mv)
    db.flush()
    return mv


# --------------------------------------------------------------------------- payments (used by the POS)

def shift_for_payment(db: Session, user: User, settings: AppSetting) -> CashShift | None:
    """The shift a payment taken by `user` belongs to.

    Returns None when the user has no open shift and shifts are optional (the old behaviour).
    """
    shift = current_shift(db, user.id)
    if shift is None and settings.require_open_shift:
        raise HTTPException(status_code=400, detail="Open a cash shift before taking payments")
    return shift


def on_payment_removed(db: Session, payment: Payment, order: Order, user: User) -> CashMovement | None:
    """Call before a payment row is deleted (a refund on the POS).

    While the payment's shift is open, deleting the payment is enough: the shift's live figures
    drop by that amount. Once the shift is closed its figures are frozen, so cash handed back
    now comes out of the remover's own open shift as a refund.
    """
    if payment.shift_id is None or payment.method != "cash":
        return None
    original = db.get(CashShift, payment.shift_id)
    if original is None or original.status == "open":
        return None
    mine = current_shift(db, user.id, lock=True)
    if mine is None:
        raise HTTPException(
            status_code=400,
            detail=f"This cash payment was taken in {original.shift_no}, which is closed. "
            "Open your own shift to give the cash back from your drawer.",
        )
    return add_movement(
        db, mine, "refund", Decimal(payment.amount), f"Refund on {order.order_no} (paid in {original.shift_no})",
        user.id, order=order,
    )


# --------------------------------------------------------------------------- close / review

def counted_from(counted_cash: Decimal | None, denominations: list[tuple[Decimal, int]]) -> Decimal:
    if denominations:
        total = q2(sum((Decimal(v) * c for v, c in denominations), ZERO))
        if counted_cash is not None and q2(counted_cash) != total:
            raise HTTPException(
                status_code=400, detail=f"Counted cash {q2(counted_cash)} does not match the notes and coins ({total})"
            )
        return total
    if counted_cash is None:
        raise HTTPException(status_code=400, detail="Enter the cash counted in the drawer")
    return q2(counted_cash)


def close_shift(
    db: Session,
    shift: CashShift,
    user: User,
    settings: AppSetting,
    counted_cash: Decimal | None,
    denominations: list[tuple[Decimal, int]] | None = None,
    notes: str = "",
) -> CashShift:
    """Count the drawer, freeze the figures and close the shift."""
    _require_open(shift)
    denominations = [(Decimal(v), int(c)) for v, c in (denominations or []) if int(c) > 0]
    counted = counted_from(counted_cash, denominations)
    f = live_figures(db, shift)
    expected = f.expected_cash
    variance = q2(counted - expected)
    tolerance = Decimal(settings.shift_variance_tolerance or 0)
    over = abs(variance) > tolerance
    notes = notes.strip()
    if over and not notes:
        raise HTTPException(
            status_code=400,
            detail="The count does not match the expected cash. Add a note explaining the difference.",
        )
    for name in FROZEN_FIELDS:
        setattr(shift, name, getattr(f, name))
    shift.expected_cash = expected
    shift.counted_cash = counted
    shift.variance = variance
    shift.over_tolerance = over
    shift.denominations = json.dumps([{"value": str(v), "count": c} for v, c in denominations]) if denominations else ""
    shift.closing_notes = notes
    shift.closed_at = _now()
    shift.closed_by_id = user.id
    shift.status = "closed"
    db.flush()
    return shift


def review_shift(db: Session, shift: CashShift, user: User, notes: str = "") -> CashShift:
    """A manager signs off a closed shift."""
    if shift.status != "closed":
        raise HTTPException(status_code=400, detail=f"Only closed shifts can be reviewed (this one is {shift.status})")
    if shift.user_id == user.id and user.role != "admin":
        raise HTTPException(status_code=403, detail="Another manager has to review your own shift")
    notes = notes.strip()
    if shift.over_tolerance and not notes:
        raise HTTPException(status_code=400, detail="This shift was over or short. Add a review note.")
    shift.status = "reviewed"
    shift.reviewed_by_id = user.id
    shift.reviewed_at = _now()
    shift.review_notes = notes
    db.flush()
    return shift


# --------------------------------------------------------------------------- reporting

def parse_denominations(raw: str) -> list[dict]:
    if not raw:
        return []
    try:
        return [{"value": Decimal(str(d["value"])), "count": int(d["count"])} for d in json.loads(raw)]
    except (ValueError, KeyError, TypeError):
        return []


def shift_summary(db: Session, shift: CashShift, hide_expected: bool = False) -> dict:
    """Everything about one shift as plain data (used by the API, the print page and agents)."""
    f = figures(db, shift)
    expected = shift.expected_cash if shift.status != "open" else f.expected_cash
    movements = db.scalars(
        select(CashMovement).where(CashMovement.shift_id == shift.id).order_by(CashMovement.id)
    ).all()
    data = {
        "id": shift.id,
        "shift_no": shift.shift_no,
        "user_id": shift.user_id,
        "user_name": shift.user.full_name if shift.user else "",
        "status": shift.status,
        "opening_float": shift.opening_float,
        "opening_notes": shift.opening_notes,
        "opened_at": shift.opened_at,
        "closed_at": shift.closed_at,
        "closed_by_name": shift.closed_by.full_name if shift.closed_by else None,
        "counted_cash": shift.counted_cash,
        "denominations": parse_denominations(shift.denominations),
        "closing_notes": shift.closing_notes,
        "expected_cash": None if hide_expected else expected,
        "variance": shift.variance,
        "over_tolerance": shift.over_tolerance,
        "cash_sales": None if hide_expected else f.cash_sales,
        "card_sales": f.card_sales,
        "online_sales": f.online_sales,
        "pay_ins": f.pay_ins,
        "pay_outs": f.pay_outs,
        "drops": f.drops,
        "cash_refunds": f.cash_refunds,
        "payment_count": f.payment_count,
        "order_count": f.order_count,
        "discount_total": f.discount_total,
        "void_count": f.void_count,
        "void_value": f.void_value,
        "total_sales": None if hide_expected else f.total_sales,
        "reviewed_at": shift.reviewed_at,
        "reviewed_by_name": shift.reviewed_by.full_name if shift.reviewed_by else None,
        "review_notes": shift.review_notes,
        "expected_hidden": hide_expected,
        "movements": [
            {
                "id": m.id, "movement_type": m.movement_type, "amount": m.amount, "reason": m.reason,
                "order_id": m.order_id, "ref_no": m.ref_no, "expense_id": m.expense_id,
                "created_by_name": m.created_by.full_name if m.created_by else None, "created_at": m.created_at,
            }
            for m in movements
        ],
    }
    return data
