"""Menu engineering API: the four-quadrant analysis (no AI) and the Menu Engineering Agent.

    GET  /api/menu-engineering          analysis for a period (and optional category); managers and admin
    GET  /api/menu-engineering/latest   the newest agent write-up (kept in the audit log)
    POST /api/menu-engineering/run      run the agent; its price ideas go to AI Approvals
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import analyst, menu_engineering as me
from ..database import SessionLocal, get_db
from ..models import User
from ..security import require_permission
from .proposals import _load_visible, proposal_out

router = APIRouter(prefix="/api/menu-engineering", tags=["menu engineering"])

viewer = require_permission(*me.VIEW_PERMISSIONS)
runner = require_permission(me.RUN_PERMISSION)


class RunIn(BaseModel):
    date_from: date | None = None
    date_to: date | None = None
    category_id: int | None = None
    request: str = Field(default="", max_length=1000)


@router.get("")
def get_analysis(
    date_from: date | None = None,
    date_to: date | None = None,
    category_id: int | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(viewer),
):
    try:
        data = me.analyse_with(db, date_from, date_to, category_id)
    except me.MenuEngineeringError as exc:
        raise me.http_error(exc) from exc
    return {
        **data,
        "class_labels": me.CLASS_LABELS,
        "class_hints": me.CLASS_HINTS,
        "agent": {"configured": me.configured(), "can_run": me.can_run(user)},
    }


@router.get("/latest")
def latest(db: Session = Depends(get_db), _: User = Depends(viewer)):
    return {"run": me.latest_run(db)}


@router.post("/run")
async def run(body: RunIn, db: Session = Depends(get_db), user: User = Depends(runner)):
    if not me.configured():
        raise HTTPException(status_code=503, detail=analyst.NOT_CONFIGURED.format(what="The Menu Engineering Agent is"))
    try:
        me.parse_period(body.date_from, body.date_to)
    except me.MenuEngineeringError as exc:
        raise me.http_error(exc) from exc
    db.close()  # the agent opens its own short sessions; don't hold a connection during the model calls
    try:
        result = await me.run_agent(user, body.date_from, body.date_to, body.category_id, body.request)
    except me.MenuEngineeringError as exc:
        raise me.http_error(exc) from exc
    except me.RunFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    with SessionLocal() as fresh:
        made = [proposal_out(fresh, _load_visible(fresh, p["id"], user)) for p in result["proposals"]]
    return {"run": result, "proposals": made}
