"""Reservations and the walk-in waitlist.

Everything here works on a SQLAlchemy session and only flushes - the caller (an API router, a
script or an AI agent tool) decides when to commit. Role checks live in the router.

How it works:
    * A reservation is a party size at a local date and time, for a number of minutes (default
      90). It can be against a table or just a party size; the host picks the table later.
    * A table cannot be booked twice for overlapping times (booked and seated bookings count).
      The table row is locked while checking, so two hosts booking at once cannot both win.
    * A party bigger than the table is refused when booking. When seating it is a warning the
      host can override (tables pushed together).
    * Seating a booking or a walk-in opens a dine-in order on the table (done by the router with
      the normal order code). If the table is booked by someone else within the stay, the host
      gets a warning first and can seat anyway.
    * A booking is "late" 15 minutes after its time while it is still booked. The host marks it
      seated, no-show or cancelled; cancelled and no-show bookings can be put back.
    * The waitlist estimate replays the floor: each table is free now, when its open order is
      likely to finish (average dine-in turn time), or after a booking that would block it.
      Waiting parties take the earliest free table that fits, in the order they arrived.

Nothing here sends SMS or messages to guests.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from .models import Customer, DiningTable, Order
from .reservation_models import Reservation, WaitlistEntry
from .utils import TZ, get_or_404

LATE_AFTER_MINUTES = 15
PAST_GRACE_MINUTES = 15  # a booking may start at most this long ago
DEFAULT_TURN_MINUTES = 60
ACTIVE = ("booked", "seated")


def now() -> datetime:
    return datetime.now(timezone.utc)


def local_dt(d: date, t: time) -> datetime:
    return datetime.combine(d, t, tzinfo=TZ)


def day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime.combine(d, time.min, tzinfo=TZ)
    return start, start + timedelta(days=1)


def end_of(r: Reservation) -> datetime:
    return r.reserved_at + timedelta(minutes=r.duration_minutes)


def is_late(r: Reservation, at: datetime | None = None) -> bool:
    at = at or now()
    return r.status == "booked" and at > r.reserved_at + timedelta(minutes=LATE_AFTER_MINUTES)


def fmt_time(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%I:%M %p").lstrip("0")


def describe(r: Reservation) -> str:
    return f"{r.guest_name} ({r.party_size}) at {fmt_time(r.reserved_at)}, {r.reservation_no}"


# --------------------------------------------------------------------------- tables / clashes

def lock_table(db: Session, table_id: int) -> DiningTable:
    """Load a table and lock its row until commit, so overlapping bookings can't race."""
    table = db.scalar(select(DiningTable).where(DiningTable.id == table_id).with_for_update())
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    if not table.is_active:
        raise HTTPException(status_code=400, detail=f"Table {table.name} is inactive")
    return table


def clashes(
    db: Session, table_id: int, start: datetime, end: datetime, exclude_id: int | None = None
) -> list[Reservation]:
    """Booked or seated reservations on a table that overlap [start, end)."""
    stmt = select(Reservation).where(
        Reservation.table_id == table_id,
        Reservation.status.in_(ACTIVE),
        Reservation.reserved_at < end,
    )
    if exclude_id:
        stmt = stmt.where(Reservation.id != exclude_id)
    return sorted(
        (r for r in db.scalars(stmt) if end_of(r) > start),
        key=lambda r: r.reserved_at,
    )


def _check_bookable(
    db: Session, table_id: int, party_size: int, start: datetime, minutes: int, exclude_id: int | None
) -> DiningTable:
    table = lock_table(db, table_id)
    if party_size > table.capacity:
        raise HTTPException(
            status_code=400, detail=f"Table {table.name} seats {table.capacity}; this party is {party_size}"
        )
    found = clashes(db, table.id, start, start + timedelta(minutes=minutes), exclude_id)
    if found:
        raise HTTPException(status_code=409, detail=f"Table {table.name} is already booked: {describe(found[0])}")
    return table


def availability(
    db: Session, d: date, t: time, party_size: int, minutes: int, exclude_id: int | None = None
) -> list[dict]:
    """Every active table with whether it fits the party and is free for the requested time."""
    start = local_dt(d, t)
    end = start + timedelta(minutes=minutes)
    tables = db.scalars(
        select(DiningTable)
        .options(joinedload(DiningTable.area))
        .where(DiningTable.is_active.is_(True))
        .order_by(DiningTable.capacity, DiningTable.name)
    ).all()
    out = []
    for tb in tables:
        found = clashes(db, tb.id, start, end, exclude_id)
        out.append({
            "table_id": tb.id,
            "name": tb.name,
            "area_name": tb.area.name if tb.area else None,
            "capacity": tb.capacity,
            "fits": tb.capacity >= party_size,
            "free": not found,
            "conflict": describe(found[0]) if found else None,
        })
    return out


def seating_warnings(
    db: Session, table: DiningTable, party_size: int, stay_minutes: int, exclude_id: int | None = None
) -> list[str]:
    """Reasons a host may not want to seat a party at this table right now."""
    warnings = []
    if party_size > table.capacity:
        warnings.append(f"Table {table.name} seats {table.capacity} and this party is {party_size}.")
    at = now()
    found = clashes(db, table.id, at, at + timedelta(minutes=stay_minutes), exclude_id)
    if found:
        warnings.append(f"Table {table.name} is booked for {describe(found[0])}.")
    return warnings


def raise_if_warnings(warnings: list[str], force: bool) -> None:
    """409 with the warnings unless the host chose to seat anyway (force)."""
    if warnings and not force:
        raise HTTPException(status_code=409, detail=" ".join(warnings) + " Seat anyway?")


# --------------------------------------------------------------------------- customers

def link_customer(db: Session, name: str, phone: str) -> Customer | None:
    """The customer with this phone, created if new (same rule as orders)."""
    if not phone:
        return None
    c = db.scalar(select(Customer).where(Customer.phone == phone))
    if c is None:
        c = Customer(name=name or phone, phone=phone)
        db.add(c)
        db.flush()
    elif name and c.name == c.phone:
        c.name = name
    return c


# --------------------------------------------------------------------------- reservations

def list_reservations(db: Session, d: date, status: str | None = None) -> list[Reservation]:
    start, end = day_bounds(d)
    stmt = (
        select(Reservation)
        .options(joinedload(Reservation.table), joinedload(Reservation.order))
        .where(Reservation.reserved_at >= start, Reservation.reserved_at < end)
        .order_by(Reservation.reserved_at, Reservation.id)
    )
    if status:
        stmt = stmt.where(Reservation.status == status)
    return list(db.scalars(stmt))


def _start_from(data, check_past: bool) -> datetime:
    start = local_dt(data.date, data.time)
    if check_past and start < now() - timedelta(minutes=PAST_GRACE_MINUTES):
        raise HTTPException(status_code=400, detail="That time has already passed")
    return start


def create_reservation(db: Session, data, user_id: int | None) -> Reservation:
    start = _start_from(data, check_past=True)
    if data.table_id:
        _check_bookable(db, data.table_id, data.party_size, start, data.duration_minutes, None)
    customer = link_customer(db, data.guest_name, data.guest_phone)
    r = Reservation(
        reservation_no="TMP",
        customer_id=customer.id if customer else None,
        guest_name=data.guest_name,
        guest_phone=data.guest_phone,
        party_size=data.party_size,
        reserved_at=start,
        duration_minutes=data.duration_minutes,
        table_id=data.table_id,
        special_requests=data.special_requests.strip(),
        status="booked",
        cancel_reason="",
        created_by_id=user_id,
    )
    db.add(r)
    db.flush()
    r.reservation_no = f"RSV-{r.id:06d}"
    return r


def update_reservation(db: Session, r: Reservation, data) -> Reservation:
    if r.status != "booked":
        raise HTTPException(status_code=400, detail=f"Only booked reservations can be changed (this one is {r.status})")
    start = local_dt(data.date, data.time)
    _start_from(data, check_past=start != r.reserved_at)
    if data.table_id:
        _check_bookable(db, data.table_id, data.party_size, start, data.duration_minutes, r.id)
    customer = link_customer(db, data.guest_name, data.guest_phone)
    r.customer_id = customer.id if customer else None
    r.guest_name = data.guest_name
    r.guest_phone = data.guest_phone
    r.party_size = data.party_size
    r.reserved_at = start
    r.duration_minutes = data.duration_minutes
    r.table_id = data.table_id
    r.special_requests = data.special_requests.strip()
    r.updated_at = now()
    db.flush()
    return r


def _require(r: Reservation, *statuses: str) -> None:
    if r.status not in statuses:
        raise HTTPException(status_code=400, detail=f"Reservation {r.reservation_no} is {r.status.replace('_', '-')}")


def cancel_reservation(db: Session, r: Reservation, reason: str) -> Reservation:
    _require(r, "booked")
    r.status = "cancelled"
    r.cancelled_at = now()
    r.cancel_reason = reason.strip()
    r.updated_at = now()
    db.flush()
    return r


def mark_no_show(db: Session, r: Reservation) -> Reservation:
    _require(r, "booked")
    r.status = "no_show"
    r.updated_at = now()
    db.flush()
    return r


def restore_reservation(db: Session, r: Reservation) -> Reservation:
    """Put a cancelled or no-show booking back to booked (a mistake), if its table is still free."""
    _require(r, "cancelled", "no_show")
    if r.table_id:
        table = lock_table(db, r.table_id)
        found = clashes(db, table.id, r.reserved_at, end_of(r), r.id)
        if found:
            raise HTTPException(
                status_code=409, detail=f"Table {table.name} has since been booked: {describe(found[0])}"
            )
    r.status = "booked"
    r.cancelled_at = None
    r.cancel_reason = ""
    r.updated_at = now()
    db.flush()
    return r


def mark_seated(db: Session, r: Reservation, table_id: int) -> Reservation:
    r.status = "seated"
    r.seated_at = now()
    r.table_id = table_id
    r.updated_at = now()
    db.flush()
    return r


def upcoming_by_table(db: Session, at: datetime | None = None, hours_ahead: int = 6) -> dict[int, Reservation]:
    """For each table, its next booked reservation that hasn't ended (late ones included)."""
    at = at or now()
    rows = db.scalars(
        select(Reservation)
        .where(
            Reservation.status == "booked",
            Reservation.table_id.is_not(None),
            Reservation.reserved_at < at + timedelta(hours=hours_ahead),
            Reservation.reserved_at > at - timedelta(hours=8),
        )
        .order_by(Reservation.reserved_at)
    ).all()
    out: dict[int, Reservation] = {}
    for r in rows:
        if end_of(r) > at and r.table_id not in out:
            out[r.table_id] = r
    return out


# --------------------------------------------------------------------------- waitlist

def avg_turn_minutes(db: Session, days: int = 30) -> int:
    """Average minutes a dine-in table is held, from completed orders; 60 if there is too little data."""
    since = now() - timedelta(days=days)
    row = db.execute(
        select(
            func.count(Order.id),
            func.avg(func.extract("epoch", Order.completed_at - Order.created_at)),
        ).where(
            Order.order_type == "dine_in",
            Order.status == "completed",
            Order.completed_at.is_not(None),
            Order.created_at >= since,
        )
    ).one()
    count, avg_seconds = row
    if not count or count < 5 or avg_seconds is None:
        return DEFAULT_TURN_MINUTES
    return int(min(180, max(20, round(float(avg_seconds) / 60))))


def waiting_entries(db: Session) -> list[WaitlistEntry]:
    return list(
        db.scalars(
            select(WaitlistEntry)
            .where(WaitlistEntry.status == "waiting")
            .order_by(WaitlistEntry.created_at, WaitlistEntry.id)
        )
    )


@dataclass
class Estimate:
    minutes: int | None
    table_id: int | None
    table_name: str | None


def _round_up(minutes: float, step: int = 5) -> int:
    return 0 if minutes <= 0 else int(math.ceil(minutes / step) * step)


def estimate_waits(db: Session, entries: list[WaitlistEntry], turn: int, at: datetime | None = None) -> dict[int, Estimate]:
    """Estimated wait for each waiting party, in queue order, by replaying when tables free up."""
    at = at or now()
    tables = db.scalars(select(DiningTable).where(DiningTable.is_active.is_(True))).all()
    open_orders = {
        o.table_id: o
        for o in db.scalars(select(Order).where(Order.status == "open", Order.table_id.is_not(None)))
    }
    booked = db.scalars(
        select(Reservation)
        .where(
            Reservation.status == "booked",
            Reservation.table_id.is_not(None),
            Reservation.reserved_at < at + timedelta(hours=12),
        )
        .order_by(Reservation.reserved_at)
    ).all()
    by_table: dict[int, list[Reservation]] = {}
    for r in booked:
        if end_of(r) > at:
            by_table.setdefault(r.table_id, []).append(r)

    def next_free(table_id: int, start: datetime) -> datetime:
        """Earliest moment >= start when a party of `turn` minutes can sit without hitting a booking."""
        for r in by_table.get(table_id, []):
            if r.reserved_at < start + timedelta(minutes=turn) and end_of(r) > start:
                start = end_of(r)
        return start

    free_at: dict[int, datetime] = {}
    for tb in tables:
        order = open_orders.get(tb.id)
        if order is not None:
            start = max(at, order.created_at + timedelta(minutes=turn))
        elif tb.status == "cleaning":
            start = at + timedelta(minutes=10)
        else:
            start = at
        free_at[tb.id] = next_free(tb.id, start)

    names = {tb.id: tb.name for tb in tables}
    caps = {tb.id: tb.capacity for tb in tables}
    out: dict[int, Estimate] = {}
    for e in entries:
        fitting = [tid for tid in free_at if caps[tid] >= e.party_size]
        if not fitting:
            out[e.id] = Estimate(None, None, None)
            continue
        best = min(fitting, key=lambda tid: (free_at[tid], caps[tid], names[tid]))
        when = free_at[best]
        out[e.id] = Estimate(_round_up((when - at).total_seconds() / 60), best, names[best])
        free_at[best] = next_free(best, when + timedelta(minutes=turn))
    return out


def add_to_waitlist(db: Session, data, user_id: int | None) -> WaitlistEntry:
    e = WaitlistEntry(
        guest_name=data.guest_name,
        guest_phone=data.guest_phone,
        party_size=data.party_size,
        quoted_wait_minutes=data.quoted_wait_minutes,
        notes=data.notes.strip(),
        status="waiting",
        created_by_id=user_id,
    )
    db.add(e)
    db.flush()
    if e.quoted_wait_minutes is None:  # quote the current estimate
        turn = avg_turn_minutes(db)
        est = estimate_waits(db, waiting_entries(db), turn).get(e.id)
        e.quoted_wait_minutes = est.minutes if est else None
        db.flush()
    return e


def update_waitlist(db: Session, e: WaitlistEntry, data) -> WaitlistEntry:
    _require_waiting(e)
    e.guest_name = data.guest_name
    e.guest_phone = data.guest_phone
    e.party_size = data.party_size
    if data.quoted_wait_minutes is not None:
        e.quoted_wait_minutes = data.quoted_wait_minutes
    e.notes = data.notes.strip()
    db.flush()
    return e


def _require_waiting(e: WaitlistEntry) -> None:
    if e.status != "waiting":
        raise HTTPException(status_code=400, detail=f"{e.guest_name} is no longer waiting ({e.status.replace('_', '-')})")


def remove_from_waitlist(db: Session, e: WaitlistEntry, status: str) -> WaitlistEntry:
    _require_waiting(e)
    e.status = status  # no_show | cancelled
    e.removed_at = now()
    db.flush()
    return e


def mark_waitlist_seated(db: Session, e: WaitlistEntry, table_id: int) -> WaitlistEntry:
    e.status = "seated"
    e.seated_at = now()
    e.table_id = table_id
    db.flush()
    return e


def get_reservation(db: Session, rid: int, lock: bool = False) -> Reservation:
    if lock:
        r = db.scalar(select(Reservation).where(Reservation.id == rid).with_for_update())
        if r is None:
            raise HTTPException(status_code=404, detail="Reservation not found")
        return r
    return get_or_404(db, Reservation, rid, "Reservation")


def get_waitlist_entry(db: Session, eid: int, lock: bool = False) -> WaitlistEntry:
    if lock:
        e = db.scalar(select(WaitlistEntry).where(WaitlistEntry.id == eid).with_for_update())
        if e is None:
            raise HTTPException(status_code=404, detail="Waitlist entry not found")
        return e
    return get_or_404(db, WaitlistEntry, eid, "Waitlist entry")
