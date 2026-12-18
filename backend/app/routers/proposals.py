"""Approvals API: actions AI agents suggest, and the people who approve or reject them.

Who sees and decides what (admin always may):
  * reorder proposals       - manager, storekeeper (a storekeeper's approval makes a draft PO)
  * price change proposals  - manager
Running an agent needs the same role as deciding the kind of proposal it makes.
"""

import json
import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from .. import analyst, approval_agents, proposals
from ..config import settings
from ..database import get_db
from ..models import AgentProposal, AgentProposalEvent, User
from ..security import require_permission
from .analyst import _friendly_error

router = APIRouter(prefix="/api/proposals", tags=["approvals"])
log = logging.getLogger("uvicorn.error")

any_decider = require_permission("ai.reorder", "ai.price_change")


class ProposalEventOut(BaseModel):
    at: datetime
    action: str
    user_name: str | None
    detail: str


class ProposalOut(BaseModel):
    id: int
    proposal_no: str
    kind: str
    kind_label: str
    status: str
    agent: str
    title: str
    reason: str
    payload: dict
    details: dict
    requested_by_name: str | None
    created_at: datetime
    decided_by_name: str | None
    decided_at: datetime | None
    decision_note: str
    result_type: str
    result_id: int | None
    result_no: str
    events: list[ProposalEventOut]


class DecisionIn(BaseModel):
    note: str = Field(default="", max_length=1000)
    # approver's edits before approving: reorder -> expected_date / lines; price change -> new_price
    changes: dict | None = None


class AgentOut(BaseModel):
    key: str
    name: str
    description: str
    kind: str
    tools: list[str]


class AgentsOut(BaseModel):
    configured: bool
    model: str
    agents: list[AgentOut]


class RunIn(BaseModel):
    request: str = Field(default="", max_length=1000)


class RunOut(BaseModel):
    summary: str
    proposals: list[ProposalOut]


def proposal_out(db: Session, p: AgentProposal) -> ProposalOut:
    spec = proposals.KINDS.get(p.kind)
    return ProposalOut(
        id=p.id, proposal_no=p.proposal_no, kind=p.kind, kind_label=spec.label if spec else p.kind, status=p.status,
        agent=p.agent, title=p.title, reason=p.reason, payload=json.loads(p.payload or "{}"),
        details=proposals.details(db, p),
        requested_by_name=p.requested_by.full_name if p.requested_by else None, created_at=p.created_at,
        decided_by_name=p.decided_by.full_name if p.decided_by else None, decided_at=p.decided_at,
        decision_note=p.decision_note, result_type=p.result_type, result_id=p.result_id, result_no=p.result_no,
        events=[
            ProposalEventOut(at=e.created_at, action=e.action, user_name=e.user.full_name if e.user else None, detail=e.detail)
            for e in p.events
        ],
    )


def _query():
    return select(AgentProposal).options(
        joinedload(AgentProposal.requested_by),
        joinedload(AgentProposal.decided_by),
        selectinload(AgentProposal.events).joinedload(AgentProposalEvent.user),
    )


def _load_visible(db: Session, proposal_id: int, user: User) -> AgentProposal:
    p = db.scalars(_query().where(AgentProposal.id == proposal_id)).unique().first()
    if p is None or not proposals.can_decide(user, p.kind):
        raise HTTPException(status_code=404, detail="Proposal not found")
    return p


def _fresh(db: Session, proposal_id: int, user: User) -> ProposalOut:
    db.expire_all()
    return proposal_out(db, _load_visible(db, proposal_id, user))


# --------------------------------------------------------------------------- agents

@router.get("/agents", response_model=AgentsOut)
def list_agents(user: User = Depends(any_decider)):
    return AgentsOut(
        configured=analyst.analyst_configured(),
        model=settings.analyst_model,
        agents=[AgentOut(key=a.key, name=a.name, description=a.description, kind=a.kind,
                         tools=approval_agents.tool_names(a)) for a in approval_agents.agents_for(user)],
    )


@router.post("/agents/{agent_key}/run", response_model=RunOut)
async def run_agent(agent_key: str, body: RunIn, db: Session = Depends(get_db), user: User = Depends(any_decider)):
    spec = approval_agents.AGENTS.get(agent_key)
    if spec is None:
        raise HTTPException(status_code=404, detail="Unknown agent")
    if not proposals.can_decide(user, spec.kind):
        raise HTTPException(status_code=403, detail="You do not have permission to run this agent")
    if not analyst.analyst_configured():
        raise HTTPException(
            status_code=503,
            detail="The AI agents are off: add OPENAI_API_KEY to backend/.env and restart the backend.",
        )
    db.close()  # the agent opens its own short sessions; don't hold a connection during the model calls
    try:
        result = await approval_agents.run_agent(agent_key, user, body.request)
    except Exception as exc:  # provider / agent failures become a readable message
        raise HTTPException(status_code=502, detail=_friendly_error(exc).replace("AI Business Analyst", spec.name)) from exc
    made = [_load_visible(db, pid, user) for pid in result["proposal_ids"]]
    return RunOut(summary=result["summary"], proposals=[proposal_out(db, p) for p in made])


# --------------------------------------------------------------------------- proposals

@router.get("/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(any_decider)):
    """Pending proposals per kind this user may decide (for the menu badge)."""
    kinds = proposals.kinds_for(user)
    counts = dict(db.execute(
        select(AgentProposal.kind, func.count(AgentProposal.id))
        .where(AgentProposal.status == "pending", AgentProposal.kind.in_(kinds))
        .group_by(AgentProposal.kind)
    ).all())
    return {"pending": sum(counts.values()), "by_kind": {k: counts.get(k, 0) for k in kinds}}


@router.get("", response_model=list[ProposalOut])
def list_proposals(
    status: str | None = None,
    kind: str | None = None,
    limit: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(any_decider),
):
    kinds = proposals.kinds_for(user)
    if kind:
        kinds = [k for k in kinds if k == kind]
    stmt = _query().where(AgentProposal.kind.in_(kinds))
    if status:
        stmt = stmt.where(AgentProposal.status == status)
    stmt = stmt.order_by(AgentProposal.id.desc()).limit(max(1, min(limit, 500)))
    return [proposal_out(db, p) for p in db.scalars(stmt).unique()]


@router.get("/{proposal_id}", response_model=ProposalOut)
def get_proposal(proposal_id: int, db: Session = Depends(get_db), user: User = Depends(any_decider)):
    return proposal_out(db, _load_visible(db, proposal_id, user))


@router.post("/{proposal_id}/approve", response_model=ProposalOut)
def approve_proposal(proposal_id: int, body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(any_decider)):
    _load_visible(db, proposal_id, user)
    try:
        proposals.approve(db, proposal_id, user, body.note, body.changes)
        db.commit()
    except HTTPException as exc:
        db.rollback()  # nothing of a failed approval is kept ...
        if exc.status_code not in (403, 404) and "already" not in str(exc.detail):
            proposals.record_failure(db, proposal_id, user, str(exc.detail))  # ... except the audit note
            db.commit()
        raise
    return _fresh(db, proposal_id, user)


@router.post("/{proposal_id}/reject", response_model=ProposalOut)
def reject_proposal(proposal_id: int, body: DecisionIn, db: Session = Depends(get_db), user: User = Depends(any_decider)):
    _load_visible(db, proposal_id, user)
    proposals.reject(db, proposal_id, user, body.note)
    db.commit()
    return _fresh(db, proposal_id, user)
