"""Operations Monitor: kitchen tickets running late, and peak hours that were short of staff.

Kitchen delays are live and fully deterministic (no AI): a ticket (one KOT of one order) is late at a
station when any of its items routed there is still "sent" or "preparing" more than
`kitchen_delay_minutes` (Settings, default 20; 0 = off) after it was sent. `sync_kitchen_alerts` raises one
alert per late ticket and station, raises it to critical at twice the limit, and clears it by itself
(status "resolved") once the station has finished the ticket. It runs every minute in the background, and
whenever the KDS asks for delays or a manager opens the Alerts screen, so it works with the scheduler off.

The staffing note compares a day's orders per hour with the staff on the published roster for that hour.
The Loss Prevention scan calls it for the day it scans (see app/loss_prevention.py).

Nothing here changes orders, items, stock or cash.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session, joinedload

from . import devices
from .alert_models import ACTIVE, Alert
from .device_models import KitchenStation
from .models import Order, OrderItem, RosterShift
from .utils import TZ, get_app_settings, today

LOCK_KEY = 74_201_913  # Postgres advisory lock: one kitchen sync at a time
WAITING = ("sent", "preparing")
MIN_STAFFED_MINUTES = 30  # a roster shift counts for an hour when it covers at least half of it


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _label(o: Order) -> str:
    if o.table is not None:
        return f"Table {o.table.name}"
    return {"takeaway": "Take-away", "delivery": "Delivery", "dine_in": "Dine-in"}.get(o.order_type, o.order_type)


# --------------------------------------------------------------------------- kitchen delays

def late_tickets(db: Session, threshold_minutes: int, now: datetime | None = None,
                 shows: Callable[[OrderItem], bool] | None = None) -> list[dict]:
    """Tickets with items waiting longer than the limit, one entry per ticket and station, oldest first.
    `shows` limits it to a paired KDS screen's items."""
    if threshold_minutes <= 0:
        return []
    now = now or _utcnow()
    cutoff = now - timedelta(minutes=threshold_minutes)
    rows = db.scalars(
        select(OrderItem)
        .join(OrderItem.order)
        .where(OrderItem.status.in_(WAITING), Order.status != "cancelled", OrderItem.sent_at.is_not(None),
               OrderItem.sent_at <= cutoff)
        .options(joinedload(OrderItem.order).joinedload(Order.table))
        .order_by(OrderItem.sent_at, OrderItem.id)
    ).all()
    if shows is not None:
        rows = [i for i in rows if shows(i)]
    if not rows:
        return []
    stations = devices.item_stations(db)
    names = dict(db.execute(select(KitchenStation.id, KitchenStation.name)).all())
    tickets: dict[tuple[int, int, int], dict] = {}
    for item in rows:
        o = item.order
        st = stations.get(item.menu_item_id)
        key = (o.id, item.kot_no or 0, st or 0)
        t = tickets.get(key)
        if t is None:
            t = tickets[key] = {
                "order_id": o.id, "order_no": o.order_no, "kot_no": item.kot_no or 0, "label": _label(o),
                "station_id": st, "station_name": names.get(st, "") if st else "",
                "sent_at": item.sent_at, "items": [],
            }
        t["sent_at"] = min(t["sent_at"], item.sent_at)
        t["items"].append({"name": item.name, "quantity": item.quantity, "status": item.status})
    out = []
    for t in tickets.values():
        minutes = int((now - t["sent_at"]).total_seconds() // 60)
        out.append({**t, "minutes": minutes, "threshold_minutes": threshold_minutes,
                    "items_waiting": sum(i["quantity"] for i in t["items"]),
                    "severity": "critical" if minutes >= 2 * threshold_minutes else "warning"})
    out.sort(key=lambda t: t["sent_at"])
    return out


def kitchen_key(t: dict) -> str:
    return f"kitchen_delay:{t['order_id']}:{t['kot_no']}:{t['station_id'] or 0}"


def _kitchen_alert_fields(t: dict) -> dict:
    where = f" at {t['station_name']}" if t["station_name"] else ""
    sent = t["sent_at"].astimezone(TZ).strftime("%H:%M")
    facts = {
        "order_no": t["order_no"], "kot_no": t["kot_no"], "ticket": t["label"], "station": t["station_name"] or "",
        "sent_at": t["sent_at"].isoformat(), "sent_time": sent, "threshold_minutes": t["threshold_minutes"],
        "items_waiting": t["items_waiting"], "items": t["items"],
    }
    items = ", ".join(f"{i['quantity']}x {i['name']}" for i in t["items"][:6])
    return {
        "severity": t["severity"],
        "title": f"{t['label']} · KOT #{t['kot_no']} is late{where}",
        "summary": (f"{t['items_waiting']} item{'s' if t['items_waiting'] != 1 else ''} sent at {sent} "
                    f"({t['order_no']}) still not ready after the {t['threshold_minutes']} minute limit: {items}."),
        "facts": json.dumps(facts, ensure_ascii=False, default=str),
        "station_name": t["station_name"] or "",
    }


def sync_kitchen_alerts(db: Session, now: datetime | None = None) -> dict:
    """Raise, update and clear kitchen delay alerts to match the tickets right now. Commits."""
    now = now or _utcnow()
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    threshold = int(get_app_settings(db).kitchen_delay_minutes or 0)
    late = {kitchen_key(t): t for t in late_tickets(db, threshold, now)}
    existing = {a.dedupe_key: a for a in db.scalars(
        select(Alert).where((Alert.kind == "kitchen_delay") & (
            Alert.status.in_(ACTIVE) | Alert.dedupe_key.in_(list(late) or [""])))
    )}
    raised = cleared = 0
    for key, t in late.items():
        fields = _kitchen_alert_fields(t)
        a = existing.get(key)
        if a is None:
            db.add(Alert(dedupe_key=key, kind="kitchen_delay", category="operations", status="open",
                         business_date=today(), link="kitchen", created_at=now, updated_at=now, **fields))
            raised += 1
        elif a.status == "resolved":  # cleared, then late again (e.g. an item moved back to preparing)
            for k, v in fields.items():
                setattr(a, k, v)
            a.status, a.resolved_at, a.updated_at = "open", None, now
            raised += 1
        elif a.status in ACTIVE and (a.severity != fields["severity"] or a.facts != fields["facts"]):
            for k, v in fields.items():
                setattr(a, k, v)
            a.updated_at = now
    for key, a in existing.items():
        if key not in late and a.status in ACTIVE:
            a.status = "resolved"
            a.resolved_at = now
            a.updated_at = now
            cleared += 1
    db.commit()
    return {"late": len(late), "raised": raised, "cleared": cleared, "threshold_minutes": threshold}


# --------------------------------------------------------------------------- staffing

def _hour_label(h: int) -> str:
    return f"{h:02d}:00-{(h + 1) % 24:02d}:00"


def staffing_facts(db: Session, day: date, orders_per_person: float, min_orders: int) -> dict | None:
    """Orders started in each hour of `day` against the people on the published roster for that hour.
    An hour is short-staffed when it had at least `min_orders` orders and more than `orders_per_person`
    orders per scheduled person (or nobody scheduled). None when nobody was on the roster that day, since
    then the restaurant isn't using the schedule and every hour would look empty."""
    start = datetime.combine(day, time.min, tzinfo=TZ)
    end = start + timedelta(days=1)
    shifts = db.execute(
        select(RosterShift.user_id, RosterShift.start_at, RosterShift.end_at)
        .where(RosterShift.status == "published", RosterShift.start_at < end, RosterShift.end_at > start)
    ).all()
    if not shifts or orders_per_person <= 0:
        return None
    created = db.scalars(
        select(Order.created_at).where(Order.created_at >= start, Order.created_at < end, Order.status != "cancelled")
    ).all()
    orders = defaultdict(int)
    for at in created:
        orders[at.astimezone(TZ).hour] += 1
    hours = []
    for h in range(24):
        h_start = start + timedelta(hours=h)
        h_end = h_start + timedelta(hours=1)
        people = set()
        for user_id, s, e in shifts:
            overlap = (min(e, h_end) - max(s, h_start)).total_seconds() / 60
            if overlap >= MIN_STAFFED_MINUTES:
                people.add(user_id)
        if not orders[h] and not people:
            continue
        per = round(orders[h] / len(people), 1) if people else None
        short = orders[h] >= min_orders and (per is None or per > orders_per_person)
        hours.append({"hour": _hour_label(h), "orders": orders[h], "staff_scheduled": len(people),
                      "orders_per_person": per, "short_staffed": short})
    flagged = [h for h in hours if h["short_staffed"]]
    busiest = max(hours, key=lambda h: h["orders"], default=None)
    return {
        "date": day.isoformat(), "weekday": day.strftime("%A"),
        "orders_per_person_limit": orders_per_person, "min_orders_per_hour": min_orders,
        "orders_total": sum(h["orders"] for h in hours),
        "busiest_hour": busiest["hour"] if busiest and busiest["orders"] else None,
        "busiest_hour_orders": busiest["orders"] if busiest else 0,
        "short_staffed_hours": flagged,
        "hours": hours,
    }
