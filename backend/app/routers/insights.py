"""AI Insights API: the morning brief on the dashboard (managers and admin)."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import analyst, insights
from ..database import SessionLocal, get_db
from ..models import User
from ..security import require_permission

router = APIRouter(prefix="/api/insights", tags=["insights"])

insights_user = require_permission(insights.INSIGHTS_PERMISSION)


@router.get("")
def read_insights(db: Session = Depends(get_db), _: User = Depends(insights_user)):
    return insights.status(db)


@router.post("/refresh")
async def refresh(db: Session = Depends(get_db), user: User = Depends(insights_user)):
    """Run the Insights Agent now. Waits for the result; a failure is stored and shown, not raised."""
    if not insights.insights_configured():
        raise HTTPException(status_code=503, detail=analyst.NOT_CONFIGURED.format(what="AI Insights are"))
    db.close()  # the agent opens its own short sessions; don't hold a connection during the model calls
    try:
        await insights.run_brief("manual", user)
    except insights.AlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    with SessionLocal() as fresh:
        return insights.status(fresh)
