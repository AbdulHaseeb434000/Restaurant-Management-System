"""Reservations (bookings) and the walk-in waitlist. See app/reservations.py for the rules."""

from datetime import date, time

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from .. import reservations as svc
from ..database import get_db
from ..models import DiningTable, Order, User
from ..reservation_models import Reservation, WaitlistEntry
from ..reservation_schemas import (
    ReasonIn,
    ReservationIn,
    ReservationOut,
    SeatIn,
    TableAvailability,
    WaitlistBoard,
    WaitlistIn,
    WaitlistOut,
)
from ..schemas import OrderCreate
from ..security import has_perm, require_permission
from ..utils import TZ, today
from . import orders as orders_router

router = APIRouter(prefix="/api", tags=["reservations"])
HOSTS = require_permission("reservations.manage")


def _out(db: Session, r: Reservation) -> ReservationOut:
    out = ReservationOut.model_validate(r)
    out.end_at = svc.end_of(r)
    out.late = svc.is_late(r)
    if r.table_id:
        t = db.get(DiningTable, r.table_id)
        out.table_name = t.name if t else None
    if r.order_id:
        o = db.get(Order, r.order_id)
        out.order_no = o.order_no if o else None
    return out


def _reload(db: Session, rid: int) -> ReservationOut:
    db.expire_all()
    return _out(db, svc.get_reservation(db, rid))


# --------------------------------------------------------------------------- reservations

@router.get("/reservations", response_model=list[ReservationOut])
def list_reservations(
    day: date | None = Query(default=None, alias="date"),
    status: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(HOSTS),
):
    return [_out(db, r) for r in svc.list_reservations(db, day or today(), status or None)]


@router.get("/reservations/availability", response_model=list[TableAvailability])
def reservation_availability(
    day: date = Query(alias="date"),
    at: time = Query(alias="time"),
    party_size: int = Query(ge=1, le=100),
    duration_minutes: int = Query(default=90, ge=15, le=480),
    exclude_id: int | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(HOSTS),
):
    return svc.availability(db, day, at, party_size, duration_minutes, exclude_id)


@router.get("/reservations/{reservation_id}", response_model=ReservationOut)
def get_reservation(reservation_id: int, db: Session = Depends(get_db), _: User = Depends(HOSTS)):
    return _out(db, svc.get_reservation(db, reservation_id))


def _when(r: Reservation) -> str:
    return r.reserved_at.astimezone(TZ).strftime("%d %b %Y %H:%M")


def _table_name(db: Session, table_id: int | None) -> str:
    t = db.get(DiningTable, table_id) if table_id else None
    return t.name if t else ""


@router.post("/reservations", response_model=ReservationOut, status_code=201)
def create_reservation(data: ReservationIn, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    r = svc.create_reservation(db, data, user.id)
    table = _table_name(db, r.table_id)
    audit.record(db, user, "reservation.create", entity_type="reservation", entity_id=r.id,
                 summary=f"{r.reservation_no} for {r.guest_name}, party of {r.party_size}, {_when(r)}"
                         + (f", table {table}" if table else ""),
                 after={"reserved_at": r.reserved_at, "party_size": r.party_size, "table": table or None})
    db.commit()
    return _reload(db, r.id)


@router.put("/reservations/{reservation_id}", response_model=ReservationOut)
def update_reservation(
    reservation_id: int, data: ReservationIn, db: Session = Depends(get_db), _: User = Depends(HOSTS)
):
    r = svc.get_reservation(db, reservation_id, lock=True)
    svc.update_reservation(db, r, data)
    db.commit()
    return _reload(db, reservation_id)


@router.post("/reservations/{reservation_id}/cancel", response_model=ReservationOut)
def cancel_reservation(
    reservation_id: int, data: ReasonIn, db: Session = Depends(get_db), user: User = Depends(HOSTS)
):
    r = svc.get_reservation(db, reservation_id, lock=True)
    svc.cancel_reservation(db, r, data.reason)
    audit.record(db, user, "reservation.cancel", entity_type="reservation", entity_id=r.id,
                 summary=f"{r.reservation_no} for {r.guest_name} cancelled" + (f": {data.reason}" if data.reason else ""))
    db.commit()
    return _reload(db, reservation_id)


@router.post("/reservations/{reservation_id}/no-show", response_model=ReservationOut)
def no_show_reservation(reservation_id: int, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    r = svc.get_reservation(db, reservation_id, lock=True)
    svc.mark_no_show(db, r)
    audit.record(db, user, "reservation.no_show", entity_type="reservation", entity_id=r.id,
                 summary=f"{r.reservation_no} for {r.guest_name} marked no-show")
    db.commit()
    return _reload(db, reservation_id)


@router.post("/reservations/{reservation_id}/restore", response_model=ReservationOut)
def restore_reservation(reservation_id: int, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    r = svc.get_reservation(db, reservation_id, lock=True)
    was = r.status
    svc.restore_reservation(db, r)
    audit.record(db, user, "reservation.restore", entity_type="reservation", entity_id=r.id,
                 summary=f"{r.reservation_no} for {r.guest_name} restored to booked (was {was.replace('_', '-')})",
                 before={"status": was}, after={"status": "booked"})
    db.commit()
    return _reload(db, reservation_id)


def _need_take_orders(user: User) -> None:
    if not has_perm(user, "orders.take"):
        raise HTTPException(status_code=403, detail="Seating a party opens an order, which needs the Take orders permission")


def _open_order(db: Session, user: User, table_id: int, guests: int, name: str, phone: str, notes: str,
                customer_id: int | None = None) -> int:
    """Open a dine-in order with the normal order code (checks the table, marks it occupied, commits)."""
    out = orders_router.create_order(
        OrderCreate(
            order_type="dine_in",
            table_id=table_id,
            customer_id=customer_id,
            customer_name=name,
            customer_phone=phone,
            guests=guests,
            notes=notes,
        ),
        db=db,
        user=user,
    )
    return out.id


@router.post("/reservations/{reservation_id}/seat", response_model=ReservationOut)
def seat_reservation(
    reservation_id: int, data: SeatIn, db: Session = Depends(get_db), user: User = Depends(HOSTS)
):
    """Seat a booked party: opens a dine-in order on the table. 409 = a warning the host can override."""
    _need_take_orders(user)
    r = svc.get_reservation(db, reservation_id, lock=True)
    if r.status != "booked":
        raise HTTPException(status_code=400, detail=f"Reservation {r.reservation_no} is {r.status.replace('_', '-')}")
    table_id = data.table_id or r.table_id
    if not table_id:
        raise HTTPException(status_code=400, detail="Pick a table to seat this party")
    table = svc.lock_table(db, table_id)
    svc.raise_if_warnings(svc.seating_warnings(db, table, r.party_size, r.duration_minutes, r.id), data.force)
    svc.mark_seated(db, r, table.id)
    note = f"Reservation {r.reservation_no}" + (f": {r.special_requests}" if r.special_requests else "")
    order_id = _open_order(db, user, table.id, r.party_size, r.guest_name, r.guest_phone, note, r.customer_id)
    r = svc.get_reservation(db, reservation_id)
    r.order_id = order_id
    order = db.get(Order, order_id)
    audit.record(db, user, "reservation.seat", entity_type="reservation", entity_id=r.id,
                 summary=f"{r.reservation_no} for {r.guest_name} seated at table {table.name}, order {order.order_no}"
                         + (" (warning overridden)" if data.force else ""),
                 after={"table": table.name, "order_no": order.order_no, "forced": data.force})
    db.commit()
    return _reload(db, reservation_id)


# --------------------------------------------------------------------------- waitlist

def _wait_out(db: Session, e: WaitlistEntry, position: int | None = None, est: svc.Estimate | None = None) -> WaitlistOut:
    out = WaitlistOut.model_validate(e)
    end = e.seated_at or e.removed_at or svc.now()
    out.waited_minutes = max(0, int((end - e.created_at).total_seconds() // 60))
    out.position = position
    if est:
        out.estimated_wait_minutes = est.minutes
        out.suggested_table_id = est.table_id
        out.suggested_table_name = est.table_name
    if e.table_id:
        t = db.get(DiningTable, e.table_id)
        out.table_name = t.name if t else None
    if e.order_id:
        o = db.get(Order, e.order_id)
        out.order_no = o.order_no if o else None
    return out


@router.get("/waitlist", response_model=WaitlistBoard)
def get_waitlist(include_done: bool = False, db: Session = Depends(get_db), _: User = Depends(HOSTS)):
    """Parties waiting now, in queue order with their estimated wait; optionally today's finished ones."""
    turn = svc.avg_turn_minutes(db)
    waiting = svc.waiting_entries(db)
    estimates = svc.estimate_waits(db, waiting, turn)
    entries = [_wait_out(db, e, i + 1, estimates.get(e.id)) for i, e in enumerate(waiting)]
    if include_done:
        start, end = svc.day_bounds(today())
        done = db.scalars(
            select(WaitlistEntry)
            .where(WaitlistEntry.status != "waiting", WaitlistEntry.created_at >= start, WaitlistEntry.created_at < end)
            .order_by(WaitlistEntry.created_at.desc())
        ).all()
        entries += [_wait_out(db, e) for e in done]
    return WaitlistBoard(avg_turn_minutes=turn, entries=entries)


@router.post("/waitlist", response_model=WaitlistOut, status_code=201)
def add_to_waitlist(data: WaitlistIn, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    e = svc.add_to_waitlist(db, data, user.id)
    db.commit()
    return _wait_out(db, e)


@router.put("/waitlist/{entry_id}", response_model=WaitlistOut)
def update_waitlist(entry_id: int, data: WaitlistIn, db: Session = Depends(get_db), _: User = Depends(HOSTS)):
    e = svc.update_waitlist(db, svc.get_waitlist_entry(db, entry_id, lock=True), data)
    db.commit()
    return _wait_out(db, e)


@router.post("/waitlist/{entry_id}/no-show", response_model=WaitlistOut)
def waitlist_no_show(entry_id: int, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    e = svc.remove_from_waitlist(db, svc.get_waitlist_entry(db, entry_id, lock=True), "no_show")
    audit.record(db, user, "waitlist.no_show", entity_type="waitlist", entity_id=e.id,
                 summary=f"Walk-in {e.guest_name} (party of {e.party_size}) marked no-show")
    db.commit()
    return _wait_out(db, e)


@router.post("/waitlist/{entry_id}/cancel", response_model=WaitlistOut)
def waitlist_cancel(entry_id: int, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    """The party left or no longer wants a table."""
    e = svc.remove_from_waitlist(db, svc.get_waitlist_entry(db, entry_id, lock=True), "cancelled")
    audit.record(db, user, "waitlist.cancel", entity_type="waitlist", entity_id=e.id,
                 summary=f"Walk-in {e.guest_name} (party of {e.party_size}) removed from the waitlist: left or cancelled")
    db.commit()
    return _wait_out(db, e)


@router.post("/waitlist/{entry_id}/seat", response_model=WaitlistOut)
def seat_waitlist(entry_id: int, data: SeatIn, db: Session = Depends(get_db), user: User = Depends(HOSTS)):
    """Seat a waiting party: opens a dine-in order on the table. 409 = a warning the host can override."""
    _need_take_orders(user)
    e = svc.get_waitlist_entry(db, entry_id, lock=True)
    if e.status != "waiting":
        raise HTTPException(status_code=400, detail=f"{e.guest_name} is no longer waiting ({e.status.replace('_', '-')})")
    if not data.table_id:
        raise HTTPException(status_code=400, detail="Pick a table to seat this party")
    table = svc.lock_table(db, data.table_id)
    turn = svc.avg_turn_minutes(db)
    svc.raise_if_warnings(svc.seating_warnings(db, table, e.party_size, turn), data.force)
    svc.mark_waitlist_seated(db, e, table.id)
    customer = svc.link_customer(db, e.guest_name, e.guest_phone)
    order_id = _open_order(
        db, user, table.id, e.party_size, e.guest_name, e.guest_phone, e.notes, customer.id if customer else None
    )
    e = svc.get_waitlist_entry(db, entry_id)
    e.order_id = order_id
    order = db.get(Order, order_id)
    audit.record(db, user, "waitlist.seat", entity_type="waitlist", entity_id=e.id,
                 summary=f"Walk-in {e.guest_name} (party of {e.party_size}) seated at table {table.name}, order {order.order_no}"
                         + (" (warning overridden)" if data.force else ""),
                 after={"table": table.name, "order_no": order.order_no, "forced": data.force})
    db.commit()
    return _wait_out(db, e)
