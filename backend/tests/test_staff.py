"""Staff roster and time clock: plan and publish shifts, clock in / out with breaks, corrections,
approval, timesheet (late, no-show, overtime, cost) and the optional link with cash shifts."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.config import settings as app_config
from tests.conftest import login

BASE = "/api/staff"
TZ = ZoneInfo(app_config.timezone)


@pytest.fixture(scope="module")
def st_env(client, admin, setup_data):
    users = (("st_cook", "kitchen", 300), ("st_waiter", "waiter", 250), ("st_mgr", "manager", 600),
             ("st_mgr2", "manager", 600), ("st_cash", "cashier", 280))
    ids = {}
    for username, role, rate in users:
        r = client.post("/api/users", headers=admin, json={
            "username": username, "full_name": username, "password": "secret123", "role": role, "hourly_rate": rate,
        })
        assert r.status_code == 201, r.text
        assert r.json()["hourly_rate"] == rate
        ids[username] = r.json()["id"]
    return {"ids": ids, **{u: login(client, u, "secret123") for u, _, _ in users}}


def _settings(client, admin, **changes):
    s = client.get("/api/settings", headers=admin).json()
    s.update(changes)
    r = client.put("/api/settings", headers=admin, json=s)
    assert r.status_code == 200, r.text
    return r.json()


def _local_now():
    return datetime.now(TZ).replace(second=0, microsecond=0)


def _shift(client, headers, user_id, start: datetime, end: datetime, **extra):
    body = {
        "user_id": user_id, "shift_date": start.date().isoformat(),
        "start_time": start.strftime("%H:%M"), "end_time": end.strftime("%H:%M"), **extra,
    }
    return client.post(f"{BASE}/roster", headers=headers, json=body)


def test_roster_plan_publish_copy(client, admin, st_env):
    mgr, cook_id, waiter = st_env["st_mgr"], st_env["ids"]["st_cook"], st_env["st_waiter"]
    week = (datetime.now(TZ).date() + timedelta(days=21))
    monday = week - timedelta(days=week.weekday())
    day = datetime.combine(monday, datetime.min.time(), tzinfo=TZ)

    # only managers plan the roster
    assert _shift(client, waiter, cook_id, day.replace(hour=9), day.replace(hour=17)).status_code == 403

    r = _shift(client, mgr, cook_id, day.replace(hour=9), day.replace(hour=17), break_minutes=60, position="Grill")
    assert r.status_code == 201, r.text
    s1 = r.json()
    assert s1["status"] == "draft" and s1["paid_hours"] == 7 and s1["estimated_cost"] == 2100

    # overnight shift: 18:00 - 02:00 next day
    tue = day + timedelta(days=1)
    r = _shift(client, mgr, cook_id, tue.replace(hour=18), tue.replace(hour=2), position="Grill")
    assert r.status_code == 201, r.text
    night = r.json()
    assert night["paid_hours"] == 8 and night["end_at"] > night["start_at"]

    # overlap, bad break and too long are refused
    assert _shift(client, mgr, cook_id, day.replace(hour=16), day.replace(hour=20)).status_code == 400
    assert _shift(client, mgr, cook_id, tue.replace(hour=9), tue.replace(hour=10), break_minutes=60).status_code == 400
    assert _shift(client, mgr, cook_id, (day + timedelta(days=3)).replace(hour=6), (day + timedelta(days=3)).replace(hour=23)).status_code == 400

    # staff do not see drafts; managers see them with costs
    q = {"date_from": monday.isoformat(), "date_to": (monday + timedelta(days=6)).isoformat()}
    assert client.get(f"{BASE}/roster", headers=waiter, params=q).json()["shifts"] == []
    roster = client.get(f"{BASE}/roster", headers=mgr, params=q).json()
    assert roster["shift_count"] == 2 and roster["paid_hours"] == 15 and roster["estimated_cost"] == 4500
    assert roster["people"][0]["user_name"] == "st_cook"

    r = client.post(f"{BASE}/roster/publish", headers=mgr, json=q)
    assert r.json()["published"] == 2
    seen = client.get(f"{BASE}/roster", headers=waiter, params=q).json()
    assert len(seen["shifts"]) == 2 and seen["estimated_cost"] is None and seen["shifts"][0]["estimated_cost"] is None

    # edit keeps it published; remove a published shift cancels it (kept for staff to see)
    r = client.put(f"{BASE}/roster/{s1['id']}", headers=mgr, json={
        "user_id": cook_id, "shift_date": monday.isoformat(), "start_time": "10:00", "end_time": "18:00", "break_minutes": 30,
    })
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "published" and r.json()["paid_hours"] == 7.5
    assert client.delete(f"{BASE}/roster/{night['id']}", headers=mgr).json()["result"] == "cancelled"
    with_cancelled = client.get(f"{BASE}/roster", headers=mgr, params={**q, "include_cancelled": True}).json()
    assert {s["status"] for s in with_cancelled["shifts"]} == {"published", "cancelled"}
    assert with_cancelled["shift_count"] == 1  # totals leave cancelled shifts out

    # copy the week: one shift copied as a draft, copying again skips it as an overlap
    nxt = monday + timedelta(days=7)
    r = client.post(f"{BASE}/roster/copy-week", headers=mgr, json={"from_week": monday.isoformat(), "to_week": nxt.isoformat()})
    assert r.json() == {"created": 1, "skipped": []}
    r = client.post(f"{BASE}/roster/copy-week", headers=mgr, json={"from_week": monday.isoformat(), "to_week": nxt.isoformat()})
    assert r.json()["created"] == 0 and r.json()["skipped"][0]["reason"] == "overlaps a shift"
    copied = client.get(f"{BASE}/roster", headers=mgr, params={"date_from": nxt.isoformat()}).json()["shifts"]
    assert copied[0]["status"] == "draft" and copied[0]["start_time"] == "10:00"
    # a draft is deleted outright
    assert client.delete(f"{BASE}/roster/{copied[0]['id']}", headers=mgr).json()["result"] == "deleted"


def test_clock_in_breaks_out_and_late(client, admin, st_env):
    mgr, cook, cook_id = st_env["st_mgr"], st_env["st_cook"], st_env["ids"]["st_cook"]
    now = _local_now()
    r = _shift(client, mgr, cook_id, now - timedelta(minutes=20), now + timedelta(hours=4), position="Grill", publish=True)
    assert r.status_code == 201, r.text
    shift = r.json()
    assert shift["status"] == "published"

    status = client.get(f"{BASE}/clock/me", headers=cook).json()
    assert status["clocked_in"] is False and status["shift"]["id"] == shift["id"]

    r = client.post(f"{BASE}/clock/in", headers=cook, json={"notes": "bus was late"})
    assert r.status_code == 200, r.text
    entry = r.json()["entry"]
    assert entry["roster_shift_id"] == shift["id"] and entry["position"] == "Grill"
    assert entry["is_late"] is True and entry["late_minutes"] >= 19
    assert client.post(f"{BASE}/clock/in", headers=cook, json={}).status_code == 400

    assert client.post(f"{BASE}/clock/break/end", headers=cook, json={}).status_code == 400
    r = client.post(f"{BASE}/clock/break/start", headers=cook, json={})
    assert r.json()["entry"]["on_break"] is True
    assert client.post(f"{BASE}/clock/break/start", headers=cook, json={}).status_code == 400
    assert client.post(f"{BASE}/clock/break/end", headers=cook, json={}).json()["entry"]["on_break"] is False

    # managers see who is on the clock; staff cannot
    on_now = client.get(f"{BASE}/clock/on-now", headers=mgr).json()
    assert any(e["user_id"] == cook_id for e in on_now)
    assert client.get(f"{BASE}/clock/on-now", headers=cook).status_code == 403

    # a waiter cannot clock the cook out; a manager can
    assert client.post(f"{BASE}/clock/out", headers=st_env["st_waiter"], json={"user_id": cook_id}).status_code == 403
    r = client.post(f"{BASE}/clock/out", headers=mgr, json={"user_id": cook_id})
    assert r.status_code == 200, r.text
    assert r.json()["clocked_in"] is False
    assert client.post(f"{BASE}/clock/out", headers=cook, json={}).status_code == 400

    entries = client.get(f"{BASE}/time-entries", headers=cook, params={"date_from": now.date().isoformat(), "date_to": now.date().isoformat()}).json()
    mine = [e for e in entries if e["id"] == entry["id"]][0]
    assert mine["status"] == "closed" and mine["left_early"] is True and mine["estimated_cost"] is None
    # staff only ever see their own entries
    assert {e["user_id"] for e in entries} == {cook_id}

    # the shift has an entry now, so it cannot be removed or moved to someone else
    assert client.delete(f"{BASE}/roster/{shift['id']}", headers=mgr).status_code == 400


def test_require_schedule_and_manager_clock_in(client, admin, st_env):
    waiter, waiter_id, mgr = st_env["st_waiter"], st_env["ids"]["st_waiter"], st_env["st_mgr"]
    _settings(client, admin, require_schedule_for_clock_in=True, clock_in_early_minutes=30)
    try:
        assert client.post(f"{BASE}/clock/in", headers=waiter, json={}).status_code == 400
        now = _local_now()
        if now.hour < 22:  # a shift starting in an hour: clock-in opens 30 minutes before it
            r = _shift(client, mgr, waiter_id, now + timedelta(minutes=60), now + timedelta(minutes=120), publish=True)
            assert r.status_code == 201, r.text
            later = r.json()["id"]
            r = client.post(f"{BASE}/clock/in", headers=waiter, json={})
            assert r.status_code == 400 and "opens at" in r.json()["detail"]
            assert client.delete(f"{BASE}/roster/{later}", headers=mgr).json()["result"] == "cancelled"
        r = _shift(client, mgr, waiter_id, now + timedelta(minutes=10), now + timedelta(hours=3), publish=True)
        assert r.status_code == 201, r.text
        # early by 10 minutes is inside the window: linked, not late; the manager clocks them in
        r = client.post(f"{BASE}/clock/in", headers=mgr, json={"user_id": waiter_id})
        assert r.status_code == 200, r.text
        assert r.json()["entry"]["roster_shift_id"] == r.json()["shift"]["id"]
        assert r.json()["entry"]["is_late"] is False
        assert client.post(f"{BASE}/clock/out", headers=waiter, json={}).status_code == 200
    finally:
        _settings(client, admin, require_schedule_for_clock_in=False)


def test_corrections_approval_and_timesheet(client, admin, st_env):
    mgr, mgr2, cook_id, mgr_id = st_env["st_mgr"], st_env["st_mgr2"], st_env["ids"]["st_cook"], st_env["ids"]["st_mgr"]
    base = (datetime.now(TZ) - timedelta(days=14)).replace(hour=9, minute=0, second=0, microsecond=0)
    monday = base - timedelta(days=base.weekday())

    # rostered shift on Monday that the cook forgot to clock in for: manager adds the entry
    r = _shift(client, mgr, cook_id, monday, monday.replace(hour=17), break_minutes=60, publish=True)
    assert r.status_code == 201, r.text
    shift = r.json()
    body = {"user_id": cook_id, "clock_in_at": monday.replace(minute=10).isoformat(),
            "clock_out_at": monday.replace(hour=17).isoformat(), "break_minutes": 60}
    assert client.post(f"{BASE}/time-entries", headers=mgr, json={**body, "reason": ""}).status_code == 422
    r = client.post(f"{BASE}/time-entries", headers=mgr, json={**body, "reason": "Forgot to clock in"})
    assert r.status_code == 201, r.text
    e1 = r.json()
    assert e1["roster_shift_id"] == shift["id"]  # matched to the rostered shift automatically
    assert e1["worked_hours"] == pytest.approx(6.83, abs=0.01) and e1["is_late"] is True
    assert e1["edit_reason"].startswith("Added by manager") and e1["estimated_cost"] == pytest.approx(2050, abs=1)
    # overlapping entry refused
    assert client.post(f"{BASE}/time-entries", headers=mgr, json={**body, "reason": "dup"}).status_code == 400

    # correct the clock-in: needs a reason, then it is not late any more
    r = client.put(f"{BASE}/time-entries/{e1['id']}", headers=mgr, json={"clock_in_at": monday.isoformat(), "reason": "Was on time, checked CCTV"})
    assert r.status_code == 200, r.text
    assert r.json()["is_late"] is False and r.json()["worked_hours"] == 7 and r.json()["edited_by_name"] == "st_mgr"

    # Tuesday and Wednesday long days: 2 x 13h = 26h in the week, overtime threshold set to 20h
    for d in (1, 2):
        day = monday + timedelta(days=d)
        r = client.post(f"{BASE}/time-entries", headers=mgr, json={
            "user_id": cook_id, "clock_in_at": day.replace(hour=8).isoformat(),
            "clock_out_at": day.replace(hour=21).isoformat(), "break_minutes": 0, "reason": "Paper timesheet",
        })
        assert r.status_code == 201, r.text
    # Thursday rostered but nobody came: a no-show
    thu = monday + timedelta(days=3)
    assert _shift(client, mgr, cook_id, thu, thu.replace(hour=15), publish=True).status_code == 201
    # a manager's own hours
    r = client.post(f"{BASE}/time-entries", headers=mgr2, json={
        "user_id": mgr_id, "clock_in_at": monday.replace(hour=10).isoformat(),
        "clock_out_at": monday.replace(hour=18).isoformat(), "reason": "Paper timesheet",
    })
    assert r.status_code == 201, r.text
    mgr_entry = r.json()

    _settings(client, admin, weekly_overtime_hours=20)
    try:
        q = {"date_from": monday.date().isoformat(), "date_to": (monday + timedelta(days=6)).date().isoformat()}
        ts = client.get(f"{BASE}/timesheet", headers=mgr, params=q).json()
        cook = [r for r in ts["rows"] if r["user_id"] == cook_id][0]
        assert cook["worked_hours"] == 33 and cook["scheduled_hours"] == 13
        assert cook["overtime_hours"] == 13 and cook["no_shows"] == 1 and cook["unapproved_entries"] == 3
        assert cook["estimated_cost"] == 9900 and ts["no_show_shifts"][0]["shift_date"] == thu.date().isoformat()
        # staff get only their own row, without money
        own = client.get(f"{BASE}/timesheet", headers=st_env["st_cook"], params=q).json()
        assert [r["user_id"] for r in own["rows"]] == [cook_id] and own["rows"][0]["estimated_cost"] is None
    finally:
        _settings(client, admin, weekly_overtime_hours=48)

    # approval: not your own hours (admin may); approved entries are locked
    entries = client.get(f"{BASE}/time-entries", headers=mgr, params={**q, "user_id": cook_id}).json()
    ids = [e["id"] for e in entries]
    assert client.post(f"{BASE}/time-entries/approve", headers=mgr, json={"entry_ids": [mgr_entry["id"]]}).status_code == 403
    assert client.post(f"{BASE}/time-entries/approve", headers=mgr, json={"entry_ids": ids}).json() == {"approved": 3}
    assert client.post(f"{BASE}/time-entries/approve", headers=admin, json={"entry_ids": [mgr_entry["id"]]}).json() == {"approved": 1}
    r = client.put(f"{BASE}/time-entries/{ids[0]}", headers=mgr, json={"break_minutes": 0, "reason": "x"})
    assert r.status_code == 400 and "locked" in r.json()["detail"]
    assert client.post(f"{BASE}/time-entries/approve", headers=st_env["st_cook"], json={"entry_ids": ids}).status_code == 403


def test_till_needs_clock_in_when_linked(client, admin, st_env):
    cash, cash_id = st_env["st_cash"], st_env["ids"]["st_cash"]
    # off (default): a till opens without clocking in, as before
    r = client.post("/api/shifts/open", headers=cash, json={"opening_float": 0})
    assert r.status_code == 201, r.text
    till = r.json()
    assert client.post(f"/api/shifts/{till['id']}/close", headers=cash, json={"counted_cash": 0}).status_code == 200

    _settings(client, admin, require_clock_in_for_till=True)
    try:
        r = client.post("/api/shifts/open", headers=cash, json={"opening_float": 500})
        assert r.status_code == 400 and "Clock in" in r.json()["detail"]
        assert client.post(f"{BASE}/clock/in", headers=cash, json={}).status_code == 200
        r = client.post("/api/shifts/open", headers=cash, json={"opening_float": 500})
        assert r.status_code == 201, r.text
        till = r.json()
        status = client.get(f"{BASE}/clock/me", headers=cash).json()
        assert status["open_cash_shift"] == till["shift_no"] and status["entry"]["cash_shifts"] == [till["shift_no"]]
        # cannot clock out with the till still open
        r = client.post(f"{BASE}/clock/out", headers=cash, json={})
        assert r.status_code == 400 and till["shift_no"] in r.json()["detail"]
        assert client.post(f"/api/shifts/{till['id']}/close", headers=cash, json={"counted_cash": 500}).status_code == 200
        assert client.post(f"{BASE}/clock/out", headers=cash, json={}).status_code == 200
    finally:
        _settings(client, admin, require_clock_in_for_till=False)
    assert cash_id


def test_members_hide_rates_from_staff(client, st_env):
    staff = client.get(f"{BASE}/members", headers=st_env["st_waiter"]).json()
    assert staff and all(m["hourly_rate"] is None for m in staff)
    mgr = client.get(f"{BASE}/members", headers=st_env["st_mgr"]).json()
    assert any(m["hourly_rate"] == 300 for m in mgr)
