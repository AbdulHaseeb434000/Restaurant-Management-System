"""Staff roster: planned work shifts - who works when, in which position.

Everything here works on a SQLAlchemy session and only flushes - the caller (an API router, a
script or an AI agent tool) decides when to commit. Role checks live in the routers. Validation
problems are raised as HTTPException(400/404) like the rest of the service layer.

How the roster works:
    * A manager plans shifts per staff member: date, start and end time (local business time),
      planned unpaid break, position (e.g. Cashier, Grill, Floor) and a note. An end time at or
      before the start time means the shift ends the next day (e.g. 18:00-02:00).
    * New shifts are drafts, which only managers see. Publishing a date range makes them visible
      to staff. Editing a published shift keeps it published, so staff see the change.
    * Removing a draft deletes it. Removing a published shift marks it cancelled, so staff can see
      that it was taken off. A shift someone has already clocked in for cannot be removed.
    * A staff member cannot have two shifts that overlap. Shifts are 15 minutes to 16 hours long.
    * "Copy week" copies one week's shifts into another week as drafts, skipping any that would
      overlap a shift already there.
    * Paid hours = length - planned break. Estimated cost = paid hours x the user's hourly rate.

This is separate from cash shifts (app/shifts.py), which are till sessions. The time clock
(app/timeclock.py) links each clock-in to the rostered shift it belongs to.

Status: draft -> published -> cancelled
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from .models import RosterShift, TimeEntry, User
from .utils import TZ, get_or_404, q2

ZERO = Decimal(0)
MIN_MINUTES = 15
MAX_HOURS = 16
STATUSES = ("draft", "published", "cancelled")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def local_dt(d: date, t: time) -> datetime:
    """A local business date and clock time as an aware datetime."""
    return datetime.combine(d, t, tzinfo=TZ)


def shift_window(shift_date: date, start: time, end: time) -> tuple[datetime, datetime]:
    """Start and end moments of a shift; an end at or before the start is on the next day."""
    start_at = local_dt(shift_date, start)
    end_day = shift_date if end > start else shift_date + timedelta(days=1)
    return start_at, local_dt(end_day, end)


def week_start(d: date) -> date:
    """The Monday of the week `d` is in."""
    return d - timedelta(days=d.weekday())


def minutes_between(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)


def hours(minutes: int | float) -> Decimal:
    return q2(Decimal(max(0, minutes)) / 60)


def paid_minutes(shift: RosterShift) -> int:
    return max(0, minutes_between(shift.start_at, shift.end_at) - (shift.break_minutes or 0))


def estimated_cost(minutes: int, rate) -> Decimal:
    return q2(Decimal(minutes) / 60 * Decimal(rate or 0))


# --------------------------------------------------------------------------- lookups

def get_shift(db: Session, shift_id: int) -> RosterShift:
    shift = db.get(RosterShift, shift_id)
    if shift is None:
        raise HTTPException(status_code=404, detail="Rostered shift not found")
    return shift


def list_shifts(
    db: Session,
    date_from: date,
    date_to: date,
    *,
    user_id: int | None = None,
    include_drafts: bool = False,
    include_cancelled: bool = False,
) -> list[RosterShift]:
    """Shifts whose shift_date is in [date_from, date_to], ordered by start."""
    if date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")
    stmt = (
        select(RosterShift)
        .options(joinedload(RosterShift.user))
        .where(RosterShift.shift_date >= date_from, RosterShift.shift_date <= date_to)
        .order_by(RosterShift.start_at, RosterShift.id)
    )
    statuses = ["published"]
    if include_drafts:
        statuses.append("draft")
    if include_cancelled:
        statuses.append("cancelled")
    stmt = stmt.where(RosterShift.status.in_(statuses))
    if user_id:
        stmt = stmt.where(RosterShift.user_id == user_id)
    return list(db.scalars(stmt).unique())


def overlapping(
    db: Session, user_id: int, start_at: datetime, end_at: datetime, exclude_id: int | None = None
) -> RosterShift | None:
    stmt = select(RosterShift).where(
        RosterShift.user_id == user_id,
        RosterShift.status != "cancelled",
        RosterShift.start_at < end_at,
        RosterShift.end_at > start_at,
    )
    if exclude_id:
        stmt = stmt.where(RosterShift.id != exclude_id)
    return db.scalars(stmt).first()


# --------------------------------------------------------------------------- create / change

@dataclass
class ShiftInput:
    user_id: int
    shift_date: date
    start_time: time
    end_time: time
    break_minutes: int = 0
    position: str = ""
    notes: str = ""


def _validate(db: Session, data: ShiftInput, exclude_id: int | None = None) -> tuple[User, datetime, datetime]:
    user = get_or_404(db, User, data.user_id, "Staff member")
    if not user.is_active:
        raise HTTPException(status_code=400, detail=f"{user.full_name} is not an active user")
    start_at, end_at = shift_window(data.shift_date, data.start_time, data.end_time)
    length = minutes_between(start_at, end_at)
    if length < MIN_MINUTES:
        raise HTTPException(status_code=400, detail=f"A shift must be at least {MIN_MINUTES} minutes long")
    if length > MAX_HOURS * 60:
        raise HTTPException(status_code=400, detail=f"A shift cannot be longer than {MAX_HOURS} hours")
    if data.break_minutes < 0 or data.break_minutes >= length:
        raise HTTPException(status_code=400, detail="The break must be shorter than the shift")
    clash = overlapping(db, user.id, start_at, end_at, exclude_id)
    if clash:
        raise HTTPException(
            status_code=400,
            detail=f"{user.full_name} already has a shift from {_fmt(clash.start_at)} to {_fmt(clash.end_at)}",
        )
    return user, start_at, end_at


def _fmt(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%a %d %b %H:%M")


def create_shift(db: Session, data: ShiftInput, created_by_id: int | None, publish: bool = False) -> RosterShift:
    _, start_at, end_at = _validate(db, data)
    shift = RosterShift(
        user_id=data.user_id,
        shift_date=data.shift_date,
        start_at=start_at,
        end_at=end_at,
        break_minutes=data.break_minutes,
        position=data.position.strip()[:40],
        notes=data.notes.strip()[:255],
        status="published" if publish else "draft",
        published_at=_now() if publish else None,
        created_by_id=created_by_id,
    )
    db.add(shift)
    db.flush()
    return shift


def update_shift(db: Session, shift: RosterShift, data: ShiftInput) -> RosterShift:
    if shift.status == "cancelled":
        raise HTTPException(status_code=400, detail="A cancelled shift cannot be changed. Add a new shift instead.")
    if data.user_id != shift.user_id and _has_time_entries(db, shift):
        raise HTTPException(status_code=400, detail="Someone has clocked in for this shift, so it cannot move to another person")
    _, start_at, end_at = _validate(db, data, exclude_id=shift.id)
    shift.user_id = data.user_id
    shift.shift_date = data.shift_date
    shift.start_at = start_at
    shift.end_at = end_at
    shift.break_minutes = data.break_minutes
    shift.position = data.position.strip()[:40]
    shift.notes = data.notes.strip()[:255]
    shift.updated_at = _now()
    db.flush()
    return shift


def _has_time_entries(db: Session, shift: RosterShift) -> bool:
    return db.scalar(select(TimeEntry.id).where(TimeEntry.roster_shift_id == shift.id).limit(1)) is not None


def remove_shift(db: Session, shift: RosterShift) -> str:
    """Delete a draft, cancel a published shift. Returns "deleted" or "cancelled"."""
    if shift.status == "cancelled":
        raise HTTPException(status_code=400, detail="This shift is already cancelled")
    if _has_time_entries(db, shift):
        raise HTTPException(status_code=400, detail="Someone has clocked in for this shift, so it cannot be removed")
    if shift.status == "draft":
        db.delete(shift)
        db.flush()
        return "deleted"
    shift.status = "cancelled"
    shift.updated_at = _now()
    db.flush()
    return "cancelled"


def publish(db: Session, date_from: date, date_to: date, user_id: int | None = None) -> int:
    """Publish every draft in the date range. Returns how many were published."""
    drafts = [s for s in list_shifts(db, date_from, date_to, user_id=user_id, include_drafts=True) if s.status == "draft"]
    now = _now()
    for s in drafts:
        s.status = "published"
        s.published_at = now
    db.flush()
    return len(drafts)


def copy_week(db: Session, from_week: date, to_week: date, created_by_id: int | None) -> dict:
    """Copy one week's (Mon-Sun) draft and published shifts into another week as drafts."""
    from_week, to_week = week_start(from_week), week_start(to_week)
    if from_week == to_week:
        raise HTTPException(status_code=400, detail="Pick two different weeks")
    offset = to_week - from_week
    created, skipped = [], []
    for s in list_shifts(db, from_week, from_week + timedelta(days=6), include_drafts=True):
        if not s.user.is_active:
            skipped.append({"user_name": s.user.full_name, "shift_date": s.shift_date + offset, "reason": "not active"})
            continue
        start_at, end_at = s.start_at + offset, s.end_at + offset
        if overlapping(db, s.user_id, start_at, end_at):
            skipped.append({"user_name": s.user.full_name, "shift_date": s.shift_date + offset, "reason": "overlaps a shift"})
            continue
        copy = RosterShift(
            user_id=s.user_id, shift_date=s.shift_date + offset, start_at=start_at, end_at=end_at,
            break_minutes=s.break_minutes, position=s.position, notes=s.notes, status="draft",
            created_by_id=created_by_id,
        )
        db.add(copy)
        db.flush()
        created.append(copy.id)
    return {"created": len(created), "skipped": skipped}


# --------------------------------------------------------------------------- reporting

def shift_summary(shift: RosterShift, show_cost: bool = False) -> dict:
    """One rostered shift as plain data (used by the API and agents)."""
    paid = paid_minutes(shift)
    return {
        "id": shift.id,
        "user_id": shift.user_id,
        "user_name": shift.user.full_name if shift.user else "",
        "user_role": shift.user.role if shift.user else "",
        "shift_date": shift.shift_date,
        "start_at": shift.start_at,
        "end_at": shift.end_at,
        "start_time": shift.start_at.astimezone(TZ).strftime("%H:%M"),
        "end_time": shift.end_at.astimezone(TZ).strftime("%H:%M"),
        "break_minutes": shift.break_minutes,
        "paid_hours": hours(paid),
        "position": shift.position,
        "notes": shift.notes,
        "status": shift.status,
        "published_at": shift.published_at,
        "estimated_cost": estimated_cost(paid, shift.user.hourly_rate) if show_cost and shift.user else None,
    }


def roster_totals(shifts: list[RosterShift], show_cost: bool = False) -> dict:
    """Scheduled hours (and cost) per person and per day for the given shifts, cancelled ones left out."""
    people: dict[int, dict] = {}
    days: dict[date, dict] = {}
    total_minutes, total_cost = 0, ZERO
    for s in shifts:
        if s.status == "cancelled":
            continue
        paid = paid_minutes(s)
        cost = estimated_cost(paid, s.user.hourly_rate)
        p = people.setdefault(s.user_id, {"user_id": s.user_id, "user_name": s.user.full_name, "shifts": 0, "minutes": 0, "cost": ZERO})
        d = days.setdefault(s.shift_date, {"day": s.shift_date, "shifts": 0, "minutes": 0, "cost": ZERO})
        for bucket in (p, d):
            bucket["shifts"] += 1
            bucket["minutes"] += paid
            bucket["cost"] += cost
        total_minutes += paid
        total_cost += cost

    def out(bucket: dict) -> dict:
        row = {k: v for k, v in bucket.items() if k not in ("minutes", "cost")}
        row["paid_hours"] = hours(bucket["minutes"])
        row["estimated_cost"] = q2(bucket["cost"]) if show_cost else None
        return row

    return {
        "people": [out(p) for p in sorted(people.values(), key=lambda x: x["user_name"])],
        "days": [out(d) for d in sorted(days.values(), key=lambda x: x["day"])],
        "paid_hours": hours(total_minutes),
        "estimated_cost": q2(total_cost) if show_cost else None,
        "shift_count": sum(p["shifts"] for p in people.values()),
    }
