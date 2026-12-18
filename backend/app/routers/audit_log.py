"""Audit Log API: read-only list with filters."""

import json
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..audit import ACTIONS
from ..database import get_db
from ..models import AuditLog, User
from ..schemas import AuditOut, AuditPage
from ..security import require_permission
from ..utils import day_range

router = APIRouter(prefix="/api/audit", tags=["audit"])

viewer = require_permission("audit.view")


def _json(text: str) -> dict | None:
    if not text:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return {"value": text}
    return value if isinstance(value, dict) else {"value": value}


@router.get("/actions")
def list_actions(_: User = Depends(viewer)):
    return [{"key": k, "label": v} for k, v in ACTIONS.items()]


@router.get("", response_model=AuditPage)
def list_audit(
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: int | None = None,
    action: str | None = None,
    entity_type: str | None = None,
    source: str | None = None,
    q: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(viewer),
):
    stmt = select(AuditLog)
    if date_from or date_to:
        start, end, *_ = day_range(date_from or date(2000, 1, 1), date_to)
        stmt = stmt.where(AuditLog.created_at >= start, AuditLog.created_at < end)
    if user_id:
        stmt = stmt.where(AuditLog.user_id == user_id)
    if action:
        # "order" matches every order.* action; "order.cancel" only that one
        stmt = stmt.where(AuditLog.action == action if "." in action else AuditLog.action.like(f"{action}.%"))
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if source:
        stmt = stmt.where(AuditLog.source == source)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(AuditLog.summary.ilike(like), AuditLog.user_name.ilike(like), AuditLog.agent.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(AuditLog.id.desc()).offset(offset).limit(limit)).all()
    items = [
        AuditOut(
            id=r.id, created_at=r.created_at, user_id=r.user_id, user_name=r.user_name, user_role=r.user_role,
            action=r.action, action_label=ACTIONS.get(r.action, r.action), entity_type=r.entity_type,
            entity_id=r.entity_id, summary=r.summary, before=_json(r.before), after=_json(r.after),
            source=r.source, agent=r.agent,
        )
        for r in rows
    ]
    return AuditPage(total=total, items=items)
