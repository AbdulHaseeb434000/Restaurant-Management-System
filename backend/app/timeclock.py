"""Staff time clock: clock in and out, breaks, manager corrections, approval and timesheets.

Everything here works on a SQLAlchemy session and only flushes - the caller (an API router, a
script or an AI agent tool) decides when to commit. Role checks live in the routers. Validation
problems are raised as HTTPException(400/403/404) like the rest of the service layer.

How the time clock works:
    * A staff member clocks in from their own login, or a manager clocks them in. One open
      clock-in per person. The clock-in is linked to their published rostered shift that is under
      way or starts within "clock in early" minutes (Settings); otherwise it is unscheduled.
      With "require a rostered shift" on, an unscheduled clock-in is refused.
    * While clocked in they can start and end breaks. Clocking out ends a running break.
      Break minutes are added up at clock-out; worked time = clock-out - clock-in - breaks.
    * A clock-in later than the shift start plus "late grace" minutes counts as late; a clock-out
      earlier than the shift end minus the same grace counts as leaving early. A published shift
      that has ended with nobody clocked in for it is a no-show.
    * A manager can add a missed entry or correct one (times, break, linked shift). Both need a
      reason, which is kept on the entry with who changed it and when.
    * A manager approves closed entries for payroll; approved entries are locked. Nobody approves
      their own entries except an admin.
    * Hours over "weekly overtime hours" (Settings) in a Monday-Sunday week are overtime.
      Labour cost estimates use the user's hourly rate at straight time (no overtime premium).

Link with cash shifts (app/shifts.py): with "require clock-in for till" on (Settings), a cash
shift can only be opened while clocked in, and must be closed before clocking out. Either way,
entries list the cash shifts the person opened while clocked in.

Status: open -> closed -> approved
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from .models import AppSetting, CashShift, RosterShift, TimeBreak, TimeEntry, User
from .roster import estimated_cost, hours, minutes_between, week_start
from .utils import TZ, get_or_404, q2

ZERO = Decimal(0)
MAX_ENTRY_HOURS = 24
LONG_ENTRY_HOURS = 16  # open longer than this: probably forgot to clock out


def _now() -> datetime:
    return datetime.now(timezone.utc)


def business_date(dt: datetime) -> date:
    return dt.astimezone(TZ).date()


# --------------------------------------------------------------------------- lookups

def current_entry(db: Session, user_id: int, lock: bool = False) -> TimeEntry | None:
    """The user's open (clocked-in) entry, if any."""
    stmt = select(TimeEntry).where(TimeEntry.user_id == user_id, TimeEntry.status == "open")
    if lock:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def get_entry(db: Session, entry_id: int, lock: bool = False) -> TimeEntry:
    stmt = select(TimeEntry).where(TimeEntry.id == entry_id)
    if lock:
        stmt = stmt.with_for_update()
    entry = db.scalars(stmt).first()
    if entry is None:
        raise HTTPException(status_code=404, detail="Time entry not found")
    return entry


def open_break(entry: TimeEntry) -> TimeBreak | None:
    return next((b for b in entry.breaks if b.end_at is None), None)


def matching_roster_shift(db: Session, user_id: int, at: datetime, settings: AppSetting) -> RosterShift | None:
    """The published shift a clock-in at `at` belongs to: under way, or starting within the early window.

    Shifts someone has already clocked in for are skipped. When several fit, the one starting
    nearest to `at` wins.
    """
    early = timedelta(minutes=int(settings.clock_in_early_minutes or 0))
    used = select(TimeEntry.roster_shift_id).where(TimeEntry.roster_shift_id.is_not(None))
    candidates = db.scalars(
        select(RosterShift).where(
            RosterShift.user_id == user_id,
            RosterShift.status == "published",
            RosterShift.start_at - early <= at,
            RosterShift.end_at > at,
            RosterShift.id.not_in(used),
        )
    ).all()
    if not candidates:
        return None
    return min(candidates, key=lambda s: abs((s.start_at - at).total_seconds()))


def next_roster_shift(db: Session, user_id: int, after: datetime) -> RosterShift | None:
    return db.scalars(
        select(RosterShift)
        .where(RosterShift.user_id == user_id, RosterShift.status == "published", RosterShift.end_at > after)
        .order_by(RosterShift.start_at)
    ).first()


def open_cash_shift(db: Session, user_id: int) -> CashShift | None:
    return db.scalars(select(CashShift).where(CashShift.user_id == user_id, CashShift.status == "open")).first()


# --------------------------------------------------------------------------- clock in / breaks / out

def clock_in(db: Session, user: User, by: User, settings: AppSetting, notes: str = "") -> TimeEntry:
    """Clock `user` in now (by themselves or by a manager `by`)."""
    if not user.is_active:
        raise HTTPException(status_code=400, detail=f"{user.full_name} is not an active user")
    if current_entry(db, user.id):
        raise HTTPException(status_code=400, detail=f"{user.full_name} is already clocked in")
    now = _now()
    shift = matching_roster_shift(db, user.id, now, settings)
    if shift is None and settings.require_schedule_for_clock_in:
        upcoming = next_roster_shift(db, user.id, now)
        if upcoming and business_date(upcoming.start_at) == business_date(now):
            opens = upcoming.start_at - timedelta(minutes=int(settings.clock_in_early_minutes or 0))
            detail = (
                f"{user.full_name}'s shift starts at {upcoming.start_at.astimezone(TZ):%H:%M}. "
                f"Clock-in opens at {opens.astimezone(TZ):%H:%M}."
            )
        else:
            detail = f"{user.full_name} has no published shift now, so they cannot clock in"
        raise HTTPException(status_code=400, detail=detail)
    entry = TimeEntry(
        user_id=user.id,
        roster_shift_id=shift.id if shift else None,
        work_date=business_date(now),
        clock_in_at=now,
        break_minutes=0,
        status="open",
        notes=notes.strip()[:255],
        clock_in_by_id=by.id,
        edit_reason="",
    )
    db.add(entry)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:  # two clock-ins at the same moment hit the one-open-entry index
        raise HTTPException(status_code=400, detail=f"{user.full_name} is already clocked in")
    return entry


def _require_open(entry: TimeEntry) -> None:
    if entry.status != "open":
        raise HTTPException(status_code=400, detail="This time entry is already clocked out")


def start_break(db: Session, entry: TimeEntry) -> TimeBreak:
    _require_open(entry)
    if open_break(entry):
        raise HTTPException(status_code=400, detail="A break is already running")
    brk = TimeBreak(entry_id=entry.id, start_at=_now())
    entry.breaks.append(brk)
    db.flush()
    return brk


def end_break(db: Session, entry: TimeEntry) -> TimeBreak:
    _require_open(entry)
    brk = open_break(entry)
    if brk is None:
        raise HTTPException(status_code=400, detail="No break is running")
    brk.end_at = _now()
    db.flush()
    return brk


def _break_total(entry: TimeEntry, until: datetime) -> int:
    seconds = sum(((b.end_at or until) - b.start_at).total_seconds() for b in entry.breaks)
    return int(max(0, seconds) // 60)


def clock_out(db: Session, entry: TimeEntry, by: User, settings: AppSetting, notes: str = "") -> TimeEntry:
    """Clock the entry's person out now; a running break ends at the same moment."""
    _require_open(entry)
    if settings.require_clock_in_for_till:
        till = open_cash_shift(db, entry.user_id)
        if till:
            raise HTTPException(
                status_code=400, detail=f"Close cash shift {till.shift_no} before clocking out"
            )
    now = _now()
    brk = open_break(entry)
    if brk:
        brk.end_at = now
    entry.clock_out_at = now
    entry.break_minutes = _break_total(entry, now)
    entry.clock_out_by_id = by.id
    entry.status = "closed"
    notes = notes.strip()
    if notes:
        entry.notes = (f"{entry.notes} | {notes}" if entry.notes else notes)[:255]
    db.flush()
    return entry


def check_can_open_till(db: Session, user: User, settings: AppSetting) -> None:
    """Called when a cash shift is opened (app/shifts.py)."""
    if settings.require_clock_in_for_till and current_entry(db, user.id) is None:
        raise HTTPException(status_code=400, detail="Clock in before opening a cash shift")


# --------------------------------------------------------------------------- manager corrections

def _validate_times(
    db: Session, user_id: int, clock_in_at: datetime, clock_out_at: datetime | None, break_minutes: int,
    exclude_id: int | None = None,
) -> None:
    now = _now()
    if clock_in_at.tzinfo is None:
        raise HTTPException(status_code=400, detail="Times must include a time zone")
    if clock_in_at > now or (clock_out_at and clock_out_at > now):
        raise HTTPException(status_code=400, detail="Times cannot be in the future")
    end = clock_out_at or now
    length = minutes_between(clock_in_at, end)
    if clock_out_at and clock_out_at <= clock_in_at:
        raise HTTPException(status_code=400, detail="Clock-out must be after clock-in")
    if length > MAX_ENTRY_HOURS * 60:
        raise HTTPException(status_code=400, detail=f"A time entry cannot be longer than {MAX_ENTRY_HOURS} hours")
    if break_minutes < 0 or (clock_out_at and break_minutes >= length):
        raise HTTPException(status_code=400, detail="The break must be shorter than the time worked")
    stmt = select(TimeEntry).where(
        TimeEntry.user_id == user_id,
        TimeEntry.clock_in_at < end,
        or_(TimeEntry.clock_out_at.is_(None), TimeEntry.clock_out_at > clock_in_at),
    )
    if exclude_id:
        stmt = stmt.where(TimeEntry.id != exclude_id)
    if db.scalars(stmt).first():
        raise HTTPException(status_code=400, detail="These times overlap another time entry for this person")


def _check_roster_link(db: Session, user_id: int, roster_shift_id: int | None, exclude_entry: int | None = None) -> None:
    if roster_shift_id is None:
        return
    shift = get_or_404(db, RosterShift, roster_shift_id, "Rostered shift")
    if shift.user_id != user_id:
        raise HTTPException(status_code=400, detail="That rostered shift belongs to someone else")
    if shift.status == "cancelled":
        raise HTTPException(status_code=400, detail="That rostered shift is cancelled")
    stmt = select(TimeEntry.id).where(TimeEntry.roster_shift_id == roster_shift_id)
    if exclude_entry:
        stmt = stmt.where(TimeEntry.id != exclude_entry)
    if db.scalar(stmt.limit(1)):
        raise HTTPException(status_code=400, detail="Another time entry is already linked to that rostered shift")


def _require_reason(reason: str) -> str:
    reason = reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="Give a reason for the change")
    return reason[:255]


def add_entry(
    db: Session,
    user_id: int,
    clock_in_at: datetime,
    clock_out_at: datetime,
    break_minutes: int,
    reason: str,
    by: User,
    roster_shift_id: int | None = None,
    settings: AppSetting | None = None,
) -> TimeEntry:
    """A manager records a missed clock-in / clock-out after the fact."""
    user = get_or_404(db, User, user_id, "Staff member")
    reason = _require_reason(reason)
    if clock_out_at is None:
        raise HTTPException(status_code=400, detail="Enter the clock-out time")
    _validate_times(db, user.id, clock_in_at, clock_out_at, break_minutes)
    if roster_shift_id is None and settings is not None:
        found = matching_roster_shift(db, user.id, clock_in_at, settings)
        roster_shift_id = found.id if found else None
    _check_roster_link(db, user.id, roster_shift_id)
    now = _now()
    entry = TimeEntry(
        user_id=user.id, roster_shift_id=roster_shift_id, work_date=business_date(clock_in_at),
        clock_in_at=clock_in_at, clock_out_at=clock_out_at, break_minutes=break_minutes, status="closed",
        notes="", clock_in_by_id=by.id, clock_out_by_id=by.id,
        edited_at=now, edited_by_id=by.id, edit_reason=f"Added by manager: {reason}"[:255],
    )
    db.add(entry)
    db.flush()
    return entry


_UNSET = object()


def edit_entry(
    db: Session,
    entry: TimeEntry,
    by: User,
    reason: str,
    *,
    clock_in_at: datetime | None = None,
    clock_out_at: datetime | None = None,
    break_minutes: int | None = None,
    roster_shift_id=_UNSET,
) -> TimeEntry:
    """A manager corrects an entry. Setting a clock-out on an open entry clocks the person out."""
    if entry.status == "approved":
        raise HTTPException(status_code=400, detail="Approved time entries are locked")
    reason = _require_reason(reason)
    new_in = clock_in_at or entry.clock_in_at
    new_out = clock_out_at or entry.clock_out_at
    new_break = entry.break_minutes if break_minutes is None else break_minutes
    _validate_times(db, entry.user_id, new_in, new_out, new_break, exclude_id=entry.id)
    if roster_shift_id is not _UNSET:
        _check_roster_link(db, entry.user_id, roster_shift_id, exclude_entry=entry.id)
        entry.roster_shift_id = roster_shift_id
    entry.clock_in_at = new_in
    entry.work_date = business_date(new_in)
    if entry.status == "open" and clock_out_at is not None:
        brk = open_break(entry)
        if brk:
            brk.end_at = max(brk.start_at, clock_out_at)
        entry.clock_out_at = clock_out_at
        entry.clock_out_by_id = by.id
        entry.status = "closed"
        if break_minutes is None:
            new_break = _break_total(entry, clock_out_at)
    elif clock_out_at is not None:
        entry.clock_out_at = clock_out_at
    entry.break_minutes = new_break
    entry.edited_at = _now()
    entry.edited_by_id = by.id
    entry.edit_reason = reason
    db.flush()
    return entry


def approve_entries(db: Session, entry_ids: list[int], by: User) -> int:
    """Approve closed entries for payroll. Returns how many were approved."""
    entries = db.scalars(select(TimeEntry).where(TimeEntry.id.in_(entry_ids)).with_for_update()).all()
    if len(entries) != len(set(entry_ids)):
        raise HTTPException(status_code=404, detail="Some time entries were not found")
    for e in entries:
        if e.status == "open":
            raise HTTPException(status_code=400, detail="Clock the person out before approving the entry")
        if e.user_id == by.id and by.role != "admin":
            raise HTTPException(status_code=403, detail="Another manager has to approve your own hours")
    now = _now()
    count = 0
    for e in entries:
        if e.status == "closed":
            e.status = "approved"
            e.approved_at = now
            e.approved_by_id = by.id
            count += 1
    db.flush()
    return count


# --------------------------------------------------------------------------- figures

def entry_minutes(entry: TimeEntry, now: datetime | None = None) -> tuple[int, int]:
    """(worked minutes, break minutes); an open entry counts up to now."""
    now = now or _now()
    end = entry.clock_out_at or now
    brk = entry.break_minutes if entry.status != "open" else _break_total(entry, now)
    return max(0, minutes_between(entry.clock_in_at, end) - brk), brk


def attendance(entry: TimeEntry, settings: AppSetting) -> dict:
    """Late / left-early minutes against the linked rostered shift."""
    shift = entry.roster_shift
    grace = int(settings.late_grace_minutes or 0)
    late = early = 0
    if shift is not None:
        late = max(0, minutes_between(shift.start_at, entry.clock_in_at))
        if entry.clock_out_at:
            early = max(0, minutes_between(entry.clock_out_at, shift.end_at))
    return {
        "late_minutes": late,
        "is_late": late > grace,
        "left_early_minutes": early,
        "left_early": early > grace,
    }


def entry_summary(
    entry: TimeEntry, settings: AppSetting, show_cost: bool = False, cash_shifts: list[str] | None = None,
    now: datetime | None = None,
) -> dict:
    """One time entry as plain data (used by the API and agents)."""
    now = now or _now()
    worked, brk = entry_minutes(entry, now)
    shift = entry.roster_shift
    running = open_break(entry) if entry.status == "open" else None
    return {
        "id": entry.id,
        "user_id": entry.user_id,
        "user_name": entry.user.full_name if entry.user else "",
        "user_role": entry.user.role if entry.user else "",
        "work_date": entry.work_date,
        "clock_in_at": entry.clock_in_at,
        "clock_out_at": entry.clock_out_at,
        "status": entry.status,
        "on_break": running is not None,
        "break_started_at": running.start_at if running else None,
        "break_minutes": brk,
        "worked_hours": hours(worked),
        "roster_shift_id": entry.roster_shift_id,
        "scheduled_start": shift.start_at if shift else None,
        "scheduled_end": shift.end_at if shift else None,
        "position": shift.position if shift else "",
        **attendance(entry, settings),
        "needs_attention": entry.status == "open" and minutes_between(entry.clock_in_at, now) > LONG_ENTRY_HOURS * 60,
        "notes": entry.notes,
        "edited_at": entry.edited_at,
        "edited_by_name": entry.edited_by.full_name if entry.edited_by else None,
        "edit_reason": entry.edit_reason,
        "approved_at": entry.approved_at,
        "approved_by_name": entry.approved_by.full_name if entry.approved_by else None,
        "cash_shifts": cash_shifts or [],
        "estimated_cost": estimated_cost(worked, entry.user.hourly_rate) if show_cost and entry.user else None,
    }


def _range(date_from: date, date_to: date) -> None:
    if date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")


def list_entries(
    db: Session, date_from: date, date_to: date, *, user_id: int | None = None, status: list[str] | None = None,
) -> list[TimeEntry]:
    _range(date_from, date_to)
    stmt = (
        select(TimeEntry)
        .options(
            joinedload(TimeEntry.user), joinedload(TimeEntry.roster_shift), joinedload(TimeEntry.edited_by),
            joinedload(TimeEntry.approved_by), selectinload(TimeEntry.breaks),
        )
        .where(TimeEntry.work_date >= date_from, TimeEntry.work_date <= date_to)
        .order_by(TimeEntry.clock_in_at.desc(), TimeEntry.id.desc())
    )
    if user_id:
        stmt = stmt.where(TimeEntry.user_id == user_id)
    if status:
        stmt = stmt.where(TimeEntry.status.in_(status))
    return list(db.scalars(stmt).unique())


def cash_shifts_by_entry(db: Session, entries: list[TimeEntry], now: datetime | None = None) -> dict[int, list[str]]:
    """Shift numbers of the cash shifts each person opened while clocked in, per entry id."""
    if not entries:
        return {}
    now = now or _now()
    start = min(e.clock_in_at for e in entries)
    tills = db.scalars(
        select(CashShift).where(
            CashShift.user_id.in_({e.user_id for e in entries}), CashShift.opened_at >= start
        ).order_by(CashShift.id)
    ).all()
    out: dict[int, list[str]] = {}
    for e in entries:
        end = e.clock_out_at or now
        out[e.id] = [t.shift_no for t in tills if t.user_id == e.user_id and e.clock_in_at <= t.opened_at <= end]
    return out


def summaries(db: Session, entries: list[TimeEntry], settings: AppSetting, show_cost: bool = False) -> list[dict]:
    now = _now()
    tills = cash_shifts_by_entry(db, entries, now)
    return [entry_summary(e, settings, show_cost, tills.get(e.id), now) for e in entries]


def my_status(db: Session, user: User, settings: AppSetting) -> dict:
    """What the clock screen shows a person: clocked in or not, on break, their shift, their till."""
    now = _now()
    entry = current_entry(db, user.id)
    shift = entry.roster_shift if entry and entry.roster_shift else None
    if shift is None:
        shift = matching_roster_shift(db, user.id, now, settings) or next_roster_shift(db, user.id, now)
    till = open_cash_shift(db, user.id)
    return {
        "user_id": user.id,
        "user_name": user.full_name,
        "clocked_in": entry is not None,
        "entry": summaries(db, [entry], settings)[0] if entry else None,
        "shift": None if shift is None else {
            "id": shift.id, "start_at": shift.start_at, "end_at": shift.end_at, "position": shift.position,
            "break_minutes": shift.break_minutes,
        },
        "open_cash_shift": till.shift_no if till else None,
        "require_clock_in_for_till": bool(settings.require_clock_in_for_till),
    }


def on_the_clock(db: Session, settings: AppSetting) -> list[dict]:
    """Everyone clocked in right now."""
    entries = db.scalars(
        select(TimeEntry)
        .options(joinedload(TimeEntry.user), joinedload(TimeEntry.roster_shift), selectinload(TimeEntry.breaks))
        .where(TimeEntry.status == "open")
        .order_by(TimeEntry.clock_in_at)
    ).unique().all()
    return summaries(db, list(entries), settings)


# --------------------------------------------------------------------------- timesheet

def no_shows(db: Session, date_from: date, date_to: date, user_id: int | None = None) -> list[RosterShift]:
    """Published shifts that have ended with nobody clocked in for them or during them."""
    _range(date_from, date_to)
    now = _now()
    stmt = (
        select(RosterShift)
        .options(joinedload(RosterShift.user))
        .where(
            RosterShift.status == "published",
            RosterShift.shift_date >= date_from,
            RosterShift.shift_date <= date_to,
            RosterShift.end_at <= now,
        )
        .order_by(RosterShift.start_at)
    )
    if user_id:
        stmt = stmt.where(RosterShift.user_id == user_id)
    out = []
    for s in db.scalars(stmt).unique():
        attended = db.scalar(
            select(TimeEntry.id).where(
                TimeEntry.user_id == s.user_id,
                or_(
                    TimeEntry.roster_shift_id == s.id,
                    (TimeEntry.clock_in_at < s.end_at)
                    & or_(TimeEntry.clock_out_at.is_(None), TimeEntry.clock_out_at > s.start_at),
                ),
            ).limit(1)
        )
        if attended is None:
            out.append(s)
    return out


def timesheet(
    db: Session, date_from: date, date_to: date, settings: AppSetting, *, user_id: int | None = None,
    show_cost: bool = False,
) -> dict:
    """Hours per person for a period: scheduled vs worked, breaks, late, no-shows, overtime, cost.

    Overtime is counted per Monday-Sunday week using only the entries inside the period, so pick
    whole weeks for an exact overtime figure.
    """
    from .roster import list_shifts, paid_minutes

    now = _now()
    entries = list_entries(db, date_from, date_to, user_id=user_id)
    shifts = list_shifts(db, date_from, date_to, user_id=user_id)
    missed = no_shows(db, date_from, date_to, user_id=user_id)
    threshold = int(Decimal(settings.weekly_overtime_hours or 0) * 60)

    rows: dict[int, dict] = {}

    def row(user: User) -> dict:
        return rows.setdefault(user.id, {
            "user_id": user.id, "user_name": user.full_name, "user_role": user.role, "rate": Decimal(user.hourly_rate or 0),
            "scheduled_shifts": 0, "scheduled_minutes": 0, "entries": 0, "worked_minutes": 0, "break_minutes": 0,
            "late_count": 0, "late_minutes": 0, "left_early_count": 0, "no_shows": 0, "open_entries": 0,
            "unapproved_entries": 0, "weeks": {},
        })

    for s in shifts:
        r = row(s.user)
        r["scheduled_shifts"] += 1
        r["scheduled_minutes"] += paid_minutes(s)
    for e in entries:
        r = row(e.user)
        worked, brk = entry_minutes(e, now)
        att = attendance(e, settings)
        r["entries"] += 1
        r["worked_minutes"] += worked
        r["break_minutes"] += brk
        if att["is_late"]:
            r["late_count"] += 1
            r["late_minutes"] += att["late_minutes"]
        if att["left_early"]:
            r["left_early_count"] += 1
        if e.status == "open":
            r["open_entries"] += 1
        elif e.status == "closed":
            r["unapproved_entries"] += 1
        wk = week_start(e.work_date)
        r["weeks"][wk] = r["weeks"].get(wk, 0) + worked
    for s in missed:
        row(s.user)["no_shows"] += 1

    out_rows = []
    totals = {"scheduled_minutes": 0, "worked_minutes": 0, "overtime_minutes": 0, "cost": ZERO}
    for r in sorted(rows.values(), key=lambda x: x["user_name"]):
        overtime = sum(max(0, m - threshold) for m in r["weeks"].values()) if threshold else 0
        cost = estimated_cost(r["worked_minutes"], r["rate"])
        totals["scheduled_minutes"] += r["scheduled_minutes"]
        totals["worked_minutes"] += r["worked_minutes"]
        totals["overtime_minutes"] += overtime
        totals["cost"] += cost
        out_rows.append({
            "user_id": r["user_id"], "user_name": r["user_name"], "user_role": r["user_role"],
            "scheduled_shifts": r["scheduled_shifts"], "scheduled_hours": hours(r["scheduled_minutes"]),
            "entries": r["entries"], "worked_hours": hours(r["worked_minutes"]), "break_hours": hours(r["break_minutes"]),
            "difference_hours": q2(hours(r["worked_minutes"]) - hours(r["scheduled_minutes"])),
            "overtime_hours": hours(overtime),
            "late_count": r["late_count"], "late_minutes": r["late_minutes"], "left_early_count": r["left_early_count"],
            "no_shows": r["no_shows"], "open_entries": r["open_entries"], "unapproved_entries": r["unapproved_entries"],
            "hourly_rate": q2(r["rate"]) if show_cost else None,
            "estimated_cost": cost if show_cost else None,
        })
    return {
        "date_from": date_from,
        "date_to": date_to,
        "weekly_overtime_hours": Decimal(settings.weekly_overtime_hours or 0),
        "rows": out_rows,
        "scheduled_hours": hours(totals["scheduled_minutes"]),
        "worked_hours": hours(totals["worked_minutes"]),
        "overtime_hours": hours(totals["overtime_minutes"]),
        "estimated_cost": q2(totals["cost"]) if show_cost else None,
        "no_show_shifts": [
            {"id": s.id, "user_id": s.user_id, "user_name": s.user.full_name, "shift_date": s.shift_date,
             "start_at": s.start_at, "end_at": s.end_at, "position": s.position}
            for s in missed
        ],
    }
