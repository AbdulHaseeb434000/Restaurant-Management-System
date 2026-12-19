"""Alerts API: Loss Prevention and Operations Monitor findings (permission alerts.view), and the KDS's
live list of late tickets (permission kitchen.view).

Alerts are read-only findings. Acknowledging, dismissing (with a reason) and reopening one only changes
the alert itself, and is recorded in the audit log.
"""

from datetime import date, datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import audit, devices, loss_prevention as lp, ops_monitor
from ..alert_models import ACTIVE, Alert
from ..database import SessionLocal, get_db
from ..models import User
from ..security import require_permission
from ..utils import get_app_settings, today

router = APIRouter(prefix="/api", tags=["alerts"])

alerts_user = require_permission(lp.PERMISSION)
MAX_LIST = 300

StatusFilter = Literal["active", "open", "acknowledged", "dismissed", "resolved", "all"]


class ScanIn(BaseModel):
    business_date: date | None = None  # default yesterday


class DismissIn(BaseModel):
    reason: str = Field(min_length=3, max_length=255)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get(db: Session, alert_id: int) -> Alert:
    a = db.scalars(select(Alert).where(Alert.id == alert_id).with_for_update()).first()
    if a is None:
        raise HTTPException(status_code=404, detail="Alert not found")
    return a


def _snap(a: Alert) -> dict:
    return {"status": a.status, "dismiss_reason": a.dismiss_reason}


def _reload(db: Session, alert_id: int) -> dict:
    a = db.scalars(select(Alert).where(Alert.id == alert_id)
                   .options(selectinload(Alert.acknowledged_by), selectinload(Alert.dismissed_by))).one()
    return lp.alert_out(a)


@router.get("/alerts")
def list_alerts(
    status: StatusFilter = "active",
    category: Literal["loss", "operations", ""] = "",
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(alerts_user),
):
    """Alerts newest first, plus counts and the last scan. Kitchen delays are brought up to date first."""
    ops_monitor.sync_kitchen_alerts(db)
    q = select(Alert).options(selectinload(Alert.acknowledged_by), selectinload(Alert.dismissed_by))
    if status == "active":
        q = q.where(Alert.status.in_(ACTIVE))
    elif status != "all":
        q = q.where(Alert.status == status)
    if category:
        q = q.where(Alert.category == category)
    if date_from:
        q = q.where(Alert.business_date >= date_from)
    if date_to:
        q = q.where(Alert.business_date <= date_to)
    severity_rank = {"critical": 0, "warning": 1, "info": 2}
    rows = db.scalars(q.order_by(Alert.created_at.desc(), Alert.id.desc()).limit(MAX_LIST)).all()
    now = _now()
    items = [lp.alert_out(a, now) for a in rows]
    if status in ("active", "open", "acknowledged"):
        items.sort(key=lambda a: (a["status"] != "open", severity_rank.get(a["severity"], 3)))
    return {**lp.status(db), "alerts": items}


@router.post("/alerts/scan")
async def run_scan(data: ScanIn, db: Session = Depends(get_db), user: User = Depends(alerts_user)):
    """Run the Loss Prevention scan now for one day (default yesterday). Waits for the result."""
    day = data.business_date
    if day is not None and day > today():
        raise HTTPException(status_code=400, detail="You can't scan a day that hasn't happened yet.")
    db.close()  # the scan opens its own short sessions; don't hold a connection during the model calls
    try:
        scan_id = await lp.run_scan("manual", user, day)
    except lp.AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with SessionLocal() as fresh:
        out = lp.status(fresh)
        out["scan_id"] = scan_id
        return out


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: int, db: Session = Depends(get_db), user: User = Depends(alerts_user)):
    a = _get(db, alert_id)
    if a.status != "open":
        raise HTTPException(status_code=400, detail=f"This alert is already {a.status}.")
    before = _snap(a)
    a.status, a.acknowledged_at, a.acknowledged_by_id, a.updated_at = "acknowledged", _now(), user.id, _now()
    audit.record(db, user, "alert.acknowledge", entity_type="alert", entity_id=a.id,
                 summary=f"Acknowledged: {a.title}", before=before, after=_snap(a))
    db.commit()
    return _reload(db, a.id)


@router.post("/alerts/{alert_id}/dismiss")
def dismiss(alert_id: int, data: DismissIn, db: Session = Depends(get_db), user: User = Depends(alerts_user)):
    a = _get(db, alert_id)
    if a.status not in ACTIVE:
        raise HTTPException(status_code=400, detail=f"This alert is already {a.status}.")
    before = _snap(a)
    reason = " ".join(data.reason.split())
    a.status, a.dismissed_at, a.dismissed_by_id, a.dismiss_reason, a.updated_at = "dismissed", _now(), user.id, reason, _now()
    audit.record(db, user, "alert.dismiss", entity_type="alert", entity_id=a.id,
                 summary=f"Dismissed: {a.title} ({reason})", before=before, after=_snap(a))
    db.commit()
    return _reload(db, a.id)


@router.post("/alerts/{alert_id}/reopen")
def reopen(alert_id: int, db: Session = Depends(get_db), user: User = Depends(alerts_user)):
    a = _get(db, alert_id)
    if a.status not in ("acknowledged", "dismissed"):
        raise HTTPException(status_code=400, detail="Only an acknowledged or dismissed alert can be reopened.")
    before = _snap(a)
    a.status, a.dismiss_reason, a.updated_at = "open", "", _now()
    audit.record(db, user, "alert.reopen", entity_type="alert", entity_id=a.id,
                 summary=f"Reopened: {a.title}", before=before, after=_snap(a))
    db.commit()
    return _reload(db, a.id)


@router.get("/kitchen/delays")
def kitchen_delays(
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("kitchen.view")),
    x_device_token: str | None = Header(default=None),
):
    """Late tickets for the KDS banner. A paired KDS screen sees only its stations' tickets."""
    ops_monitor.sync_kitchen_alerts(db)  # raise / clear the managers' alerts too
    threshold = int(get_app_settings(db).kitchen_delay_minutes or 0)
    screen = devices.device_for_token(db, x_device_token)
    shows = None
    if screen is not None:
        stations, mine = devices.item_stations(db), screen.station_ids
        shows = lambda item: devices.routes_to(mine, stations.get(item.menu_item_id))  # noqa: E731
    late = ops_monitor.late_tickets(db, threshold, shows=shows)
    return {
        "threshold_minutes": threshold,
        "late": [
            {"order_id": t["order_id"], "order_no": t["order_no"], "kot_no": t["kot_no"], "label": t["label"],
             "station_name": t["station_name"], "minutes": t["minutes"], "items_waiting": t["items_waiting"],
             "severity": t["severity"], "sent_at": t["sent_at"].isoformat()}
            for t in late
        ],
    }


@router.get("/alerts/summary")
def summary(db: Session = Depends(get_db), _: User = Depends(alerts_user)):
    """Counts only (for badges)."""
    ops_monitor.sync_kitchen_alerts(db)
    return lp.counts(db)
