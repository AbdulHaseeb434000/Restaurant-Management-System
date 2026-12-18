"""Staff roster and time clock API. Business rules live in app/roster.py and app/timeclock.py;
this module adds roles and serialisation.

Roles (admin always allowed):
  * see the published roster, clock in / out and take breaks for themselves - every role
  * see their own time entries and timesheet                               - every role
  * plan, publish, copy and remove roster shifts, see drafts               - manager
  * clock someone else in / out, add or correct entries, approve them      - manager
  * see hourly rates and labour cost estimates                             - manager
A manager cannot approve their own hours (an admin can).
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import roster, timeclock
from ..database import get_db
from ..models import User
from ..schemas import (
    ApproveIn,
    ClockIn,
    ClockStatusOut,
    RosterCopyIn,
    RosterCopyOut,
    RosterOut,
    RosterRangeIn,
    RosterShiftIn,
    RosterShiftOut,
    StaffMemberOut,
    TimeEntryCreate,
    TimeEntryOut,
    TimeEntryUpdate,
    TimesheetOut,
)
from ..security import get_current_user, has_perm, require_permission
from ..utils import get_app_settings, get_or_404, today

router = APIRouter(prefix="/api/staff", tags=["staff"])

manager = require_permission("staff.manage")


def _is_manager(user: User) -> bool:
    return has_perm(user, "staff.manage")


def _shift_input(data: RosterShiftIn) -> roster.ShiftInput:
    return roster.ShiftInput(
        user_id=data.user_id, shift_date=data.shift_date, start_time=data.start_time, end_time=data.end_time,
        break_minutes=data.break_minutes, position=data.position, notes=data.notes,
    )


def _default_week(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    if date_from is None:
        date_from = roster.week_start(date_to or today())
    if date_to is None:
        date_to = date_from + timedelta(days=6)
    if (date_to - date_from).days > 92:
        raise HTTPException(status_code=400, detail="Pick a period of at most 3 months")
    return date_from, date_to


# --------------------------------------------------------------------------- people

@router.get("/members", response_model=list[StaffMemberOut])
def members(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Active staff, for the roster grid and pickers. Rates only for managers."""
    show = _is_manager(user)
    rows = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.full_name)).all()
    return [
        StaffMemberOut(id=u.id, full_name=u.full_name, role=u.role, hourly_rate=u.hourly_rate if show else None)
        for u in rows
    ]


# --------------------------------------------------------------------------- roster

@router.get("/roster", response_model=RosterOut)
def get_roster(
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: int | None = None,
    include_cancelled: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Shifts in a period (default: this week). Staff see published shifts; managers also drafts."""
    date_from, date_to = _default_week(date_from, date_to)
    is_mgr = _is_manager(user)
    shifts = roster.list_shifts(
        db, date_from, date_to, user_id=user_id, include_drafts=is_mgr, include_cancelled=include_cancelled
    )
    totals = roster.roster_totals(shifts, show_cost=is_mgr)
    return RosterOut(
        date_from=date_from, date_to=date_to,
        shifts=[roster.shift_summary(s, show_cost=is_mgr) for s in shifts],
        **totals,
    )


@router.post("/roster", response_model=RosterShiftOut, status_code=201)
def create_roster_shift(data: RosterShiftIn, db: Session = Depends(get_db), user: User = Depends(manager)):
    shift = roster.create_shift(db, _shift_input(data), user.id, publish=data.publish)
    db.commit()
    return roster.shift_summary(shift, show_cost=True)


@router.put("/roster/{shift_id}", response_model=RosterShiftOut)
def update_roster_shift(shift_id: int, data: RosterShiftIn, db: Session = Depends(get_db), _: User = Depends(manager)):
    shift = roster.update_shift(db, roster.get_shift(db, shift_id), _shift_input(data))
    db.commit()
    db.refresh(shift)
    return roster.shift_summary(shift, show_cost=True)


@router.delete("/roster/{shift_id}")
def remove_roster_shift(shift_id: int, db: Session = Depends(get_db), _: User = Depends(manager)):
    result = roster.remove_shift(db, roster.get_shift(db, shift_id))
    db.commit()
    return {"result": result}


@router.post("/roster/publish")
def publish_roster(data: RosterRangeIn, db: Session = Depends(get_db), _: User = Depends(manager)):
    count = roster.publish(db, data.date_from, data.date_to, data.user_id)
    db.commit()
    return {"published": count}


@router.post("/roster/copy-week", response_model=RosterCopyOut)
def copy_week(data: RosterCopyIn, db: Session = Depends(get_db), user: User = Depends(manager)):
    result = roster.copy_week(db, data.from_week, data.to_week, user.id)
    db.commit()
    return result


# --------------------------------------------------------------------------- time clock

def _target(db: Session, data: ClockIn, user: User) -> User:
    if data.user_id is None or data.user_id == user.id:
        return user
    if not _is_manager(user):
        raise HTTPException(status_code=403, detail="Only a manager can clock someone else in or out")
    return get_or_404(db, User, data.user_id, "Staff member")


def _open_entry(db: Session, person: User):
    entry = timeclock.current_entry(db, person.id, lock=True)
    if entry is None:
        raise HTTPException(status_code=400, detail=f"{person.full_name} is not clocked in")
    return entry


def _status(db: Session, person: User) -> ClockStatusOut:
    return ClockStatusOut.model_validate(timeclock.my_status(db, person, get_app_settings(db)))


@router.get("/clock/me", response_model=ClockStatusOut)
def clock_status(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _status(db, user)


@router.get("/clock/on-now", response_model=list[TimeEntryOut])
def on_now(db: Session = Depends(get_db), _: User = Depends(manager)):
    return timeclock.on_the_clock(db, get_app_settings(db))


@router.post("/clock/in", response_model=ClockStatusOut)
def clock_in(data: ClockIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    person = _target(db, data, user)
    timeclock.clock_in(db, person, user, get_app_settings(db), data.notes)
    db.commit()
    return _status(db, person)


@router.post("/clock/out", response_model=ClockStatusOut)
def clock_out(data: ClockIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    person = _target(db, data, user)
    timeclock.clock_out(db, _open_entry(db, person), user, get_app_settings(db), data.notes)
    db.commit()
    return _status(db, person)


@router.post("/clock/break/start", response_model=ClockStatusOut)
def break_start(data: ClockIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    person = _target(db, data, user)
    timeclock.start_break(db, _open_entry(db, person))
    db.commit()
    return _status(db, person)


@router.post("/clock/break/end", response_model=ClockStatusOut)
def break_end(data: ClockIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    person = _target(db, data, user)
    timeclock.end_break(db, _open_entry(db, person))
    db.commit()
    return _status(db, person)


# --------------------------------------------------------------------------- time entries / timesheet

@router.get("/time-entries", response_model=list[TimeEntryOut])
def list_time_entries(
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: int | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    date_from, date_to = _default_week(date_from, date_to)
    is_mgr = _is_manager(user)
    if not is_mgr:
        user_id = user.id
    entries = timeclock.list_entries(
        db, date_from, date_to, user_id=user_id, status=status.split(",") if status else None
    )
    return timeclock.summaries(db, entries, get_app_settings(db), show_cost=is_mgr)


@router.post("/time-entries", response_model=TimeEntryOut, status_code=201)
def add_time_entry(data: TimeEntryCreate, db: Session = Depends(get_db), user: User = Depends(manager)):
    settings = get_app_settings(db)
    entry = timeclock.add_entry(
        db, data.user_id, data.clock_in_at, data.clock_out_at, data.break_minutes, data.reason, user,
        roster_shift_id=data.roster_shift_id, settings=settings,
    )
    db.commit()
    return timeclock.summaries(db, [timeclock.get_entry(db, entry.id)], settings, show_cost=True)[0]


@router.put("/time-entries/{entry_id}", response_model=TimeEntryOut)
def edit_time_entry(entry_id: int, data: TimeEntryUpdate, db: Session = Depends(get_db), user: User = Depends(manager)):
    entry = timeclock.get_entry(db, entry_id, lock=True)
    kwargs = {}
    if data.unlink_roster_shift:
        kwargs["roster_shift_id"] = None
    elif data.roster_shift_id is not None:
        kwargs["roster_shift_id"] = data.roster_shift_id
    timeclock.edit_entry(
        db, entry, user, data.reason, clock_in_at=data.clock_in_at, clock_out_at=data.clock_out_at,
        break_minutes=data.break_minutes, **kwargs,
    )
    db.commit()
    db.refresh(entry)
    return timeclock.summaries(db, [entry], get_app_settings(db), show_cost=True)[0]


@router.post("/time-entries/approve")
def approve_time_entries(data: ApproveIn, db: Session = Depends(get_db), user: User = Depends(manager)):
    count = timeclock.approve_entries(db, data.entry_ids, user)
    db.commit()
    return {"approved": count}


@router.get("/timesheet", response_model=TimesheetOut)
def get_timesheet(
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Hours per person (default: this week). Staff get only their own row."""
    date_from, date_to = _default_week(date_from, date_to)
    is_mgr = _is_manager(user)
    if not is_mgr:
        user_id = user.id
    return timeclock.timesheet(db, date_from, date_to, get_app_settings(db), user_id=user_id, show_cost=is_mgr)
