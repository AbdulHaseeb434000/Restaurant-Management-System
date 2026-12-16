"""Cash shifts API. Business rules live in app/shifts.py; this module adds roles and serialisation.

Roles (admin always allowed):
  * open / close own shift, cash in / out on own shift - cashier, manager
  * see own shifts                                     - cashier, manager
  * see every shift, close or move cash on anyone's    - manager
  * review a closed shift                              - manager (not their own shift; admin may)
With "blind close" on (Settings), a cashier does not see the expected cash of their own open shift.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .. import shifts
from ..database import get_db
from ..models import CashShift, User
from ..schemas import CashMovementIn, ShiftCloseIn, ShiftOpenIn, ShiftOut, ShiftReviewIn
from ..security import CASHIERS, require_roles
from ..utils import day_range, get_app_settings

router = APIRouter(prefix="/api/shifts", tags=["shifts"])

till_user = require_roles(*CASHIERS)
manager = require_roles("manager")


def _is_manager(user: User) -> bool:
    return user.role in ("admin", "manager")


def _out(db: Session, shift: CashShift, user: User) -> ShiftOut:
    hide = (
        shift.status == "open"
        and shift.user_id == user.id
        and not _is_manager(user)
        and bool(get_app_settings(db).blind_close)
    )
    return ShiftOut.model_validate(shifts.shift_summary(db, shift, hide_expected=hide))


def _visible(shift: CashShift, user: User) -> None:
    if shift.user_id != user.id and not _is_manager(user):
        raise HTTPException(status_code=403, detail="You can only see your own shifts")


@router.get("/current", response_model=ShiftOut | None)
def my_current_shift(db: Session = Depends(get_db), user: User = Depends(till_user)):
    shift = shifts.current_shift(db, user.id)
    return _out(db, shift, user) if shift else None


@router.post("/open", response_model=ShiftOut, status_code=201)
def open_shift(data: ShiftOpenIn, db: Session = Depends(get_db), user: User = Depends(till_user)):
    shift = shifts.open_shift(db, user, data.opening_float, data.notes)
    db.commit()
    return _out(db, shift, user)


@router.get("", response_model=list[ShiftOut])
def list_shifts(
    status: str | None = None,
    user_id: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(till_user),
):
    stmt = (
        select(CashShift)
        .options(joinedload(CashShift.user), joinedload(CashShift.closed_by), joinedload(CashShift.reviewed_by))
        .order_by(CashShift.id.desc())
        .limit(min(limit, 1000))
    )
    if not _is_manager(user):
        stmt = stmt.where(CashShift.user_id == user.id)
    elif user_id:
        stmt = stmt.where(CashShift.user_id == user_id)
    if status:
        stmt = stmt.where(CashShift.status.in_(status.split(",")))
    if date_from or date_to:
        start, end, *_ = day_range(date_from, date_to)
        stmt = stmt.where(CashShift.opened_at >= start, CashShift.opened_at < end)
    return [_out(db, s, user) for s in db.scalars(stmt).unique()]


@router.get("/{shift_id}", response_model=ShiftOut)
def get_shift(shift_id: int, db: Session = Depends(get_db), user: User = Depends(till_user)):
    shift = shifts.get_shift(db, shift_id)
    _visible(shift, user)
    return _out(db, shift, user)


@router.post("/{shift_id}/movements", response_model=ShiftOut, status_code=201)
def add_movement(shift_id: int, data: CashMovementIn, db: Session = Depends(get_db), user: User = Depends(till_user)):
    shift = shifts.get_shift(db, shift_id, lock=True)
    if shift.user_id != user.id and not _is_manager(user):
        raise HTTPException(status_code=403, detail="You can only move cash in your own shift")
    shifts.add_movement(
        db, shift, data.movement_type, data.amount, data.reason, user.id,
        expense_category_id=data.expense_category_id,
    )
    db.commit()
    return _out(db, shift, user)


@router.post("/{shift_id}/close", response_model=ShiftOut)
def close_shift(shift_id: int, data: ShiftCloseIn, db: Session = Depends(get_db), user: User = Depends(till_user)):
    shift = shifts.get_shift(db, shift_id, lock=True)
    if shift.user_id != user.id and not _is_manager(user):
        raise HTTPException(status_code=403, detail="You can only close your own shift")
    shifts.close_shift(
        db, shift, user, get_app_settings(db), data.counted_cash,
        [(d.value, d.count) for d in data.denominations], data.notes,
    )
    db.commit()
    return _out(db, shift, user)


@router.post("/{shift_id}/review", response_model=ShiftOut)
def review_shift(shift_id: int, data: ShiftReviewIn, db: Session = Depends(get_db), user: User = Depends(manager)):
    shift = shifts.get_shift(db, shift_id, lock=True)
    shifts.review_shift(db, shift, user, data.notes)
    db.commit()
    return _out(db, shift, user)
