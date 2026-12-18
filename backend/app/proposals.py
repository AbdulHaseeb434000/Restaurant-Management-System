"""Agent proposals: actions an AI agent suggests that a person approves or rejects.

An agent can only *create* a proposal row. Nothing in the business data changes until a user with the
right role approves it; approval then runs the app's normal logic (the same functions the screens use)
as that user, inside one transaction, and records what it created. Every step is kept in an audit trail.

Kinds:
    reorder       -> a purchase order for one supplier (via purchasing.create_purchase_order). A manager's
                     approval also approves the PO; a storekeeper's approval leaves it as a draft PO for a
                     manager, exactly as if the storekeeper had raised it by hand.
    price_change  -> a new selling price for one menu item. Managers only. Refused if the price was
                     changed by someone else after the proposal was made.

Like the rest of the service layer this only flushes; the caller commits.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import HTTPException
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, purchasing
from .models import AgentProposal, AgentProposalEvent, InventoryItem, MenuItem, Supplier, User
from .schemas import NonNegNum, PosNum, PurchaseOrderIn, PurchaseOrderLineIn
from .security import has_perm
from .utils import q2, today

STATUSES = ("pending", "approved", "rejected")
MAX_REORDER_LINES = 30
MAX_PRICE_CHANGE_PCT = Decimal(25)  # a price proposal may move the price by at most this much either way
REASON_MAX = 2000


class ProposalError(ValueError):
    """A proposal that cannot be created (bad ids, duplicate, outside the limits). Message is user-readable."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _money(v) -> float:
    return float(q2(v or 0))


# --------------------------------------------------------------------------- payloads

class ReorderLine(BaseModel):
    item_id: int
    quantity: PosNum
    unit_cost: NonNegNum


class ReorderPayload(BaseModel):
    supplier_id: int
    expected_date: date | None = None
    lines: list[ReorderLine] = Field(min_length=1, max_length=MAX_REORDER_LINES)

    @field_validator("lines")
    @classmethod
    def _unique_items(cls, lines: list[ReorderLine]) -> list[ReorderLine]:
        if len({line.item_id for line in lines}) != len(lines):
            raise ValueError("each item can appear only once")
        return lines


class PriceChangePayload(BaseModel):
    menu_item_id: int
    old_price: NonNegNum
    new_price: PosNum


def _json(model: BaseModel) -> str:
    return model.model_dump_json()


# --------------------------------------------------------------------------- kinds

@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    permission: str  # who may see and decide (admin always may); see app/permissions.py
    payload_model: type[BaseModel]
    validate: Callable[[Session, BaseModel, int | None], str]  # -> title; raises ProposalError
    details: Callable[[Session, BaseModel], dict]  # current data for the approval screen
    execute: Callable[[Session, AgentProposal, BaseModel, User], tuple[str, int, str]]


def _pending_of_kind(db: Session, kind: str, exclude_id: int | None) -> list[AgentProposal]:
    stmt = select(AgentProposal).where(AgentProposal.kind == kind, AgentProposal.status == "pending")
    if exclude_id is not None:
        stmt = stmt.where(AgentProposal.id != exclude_id)
    return list(db.scalars(stmt))


# ---- reorder

def _validate_reorder(db: Session, p: ReorderPayload, proposal_id: int | None) -> str:
    supplier = db.get(Supplier, p.supplier_id)
    if supplier is None:
        raise ProposalError(f"Supplier #{p.supplier_id} not found")
    if not supplier.is_active:
        raise ProposalError(f"Supplier '{supplier.name}' is inactive")
    items = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_([ln.item_id for ln in p.lines])))}
    for line in p.lines:
        item = items.get(line.item_id)
        if item is None:
            raise ProposalError(f"Inventory item #{line.item_id} not found")
        if not item.is_active:
            raise ProposalError(f"Inventory item '{item.name}' is inactive")
    if p.expected_date and p.expected_date < today():
        raise ProposalError("expected_date cannot be in the past")
    # one open suggestion per item, so the approver never sees the same item twice
    wanted = set(items)
    for other in _pending_of_kind(db, "reorder", proposal_id):
        clash = wanted & {ln["item_id"] for ln in json.loads(other.payload).get("lines", [])}
        if clash:
            names = ", ".join(sorted(items[i].name for i in clash))
            raise ProposalError(f"{names} already on pending proposal {other.proposal_no}")
    total = sum((ln.quantity * ln.unit_cost for ln in p.lines), Decimal(0))
    n = len(p.lines)
    return f"Order {n} item{'s' if n != 1 else ''} from {supplier.name} (about {_money(total):,.2f})"


def _reorder_details(db: Session, p: ReorderPayload) -> dict:
    supplier = db.get(Supplier, p.supplier_id)
    items = {i.id: i for i in db.scalars(select(InventoryItem).where(InventoryItem.id.in_([ln.item_id for ln in p.lines])))}
    on_order = purchasing.on_order_quantities(db, list(items))
    lines, total = [], Decimal(0)
    for ln in p.lines:
        item = items.get(ln.item_id)
        line_total = q2(ln.quantity * ln.unit_cost)
        total += line_total
        lines.append({
            "item_id": ln.item_id,
            "item_name": item.name if item else f"#{ln.item_id}",
            "unit_name": item.unit.abbreviation if item and item.unit else "",
            "store_qty": float(item.store_qty) if item else None,
            "reorder_level": float(item.reorder_level) if item else None,
            "on_order": float(on_order.get(ln.item_id, 0)),
            "last_purchase_price": float(item.last_purchase_price) if item else None,
            "quantity": float(ln.quantity),
            "unit_cost": float(ln.unit_cost),
            "line_total": float(line_total),
        })
    return {
        "supplier_id": p.supplier_id,
        "supplier_name": supplier.name if supplier else f"#{p.supplier_id}",
        "expected_date": p.expected_date.isoformat() if p.expected_date else None,
        "lines": lines,
        "total": float(q2(total)),
    }


def _execute_reorder(db: Session, proposal: AgentProposal, p: ReorderPayload, user: User) -> tuple[str, int, str]:
    note = f"Raised from {proposal.proposal_no} ({proposal.agent}), approved by {user.full_name}."
    if proposal.reason:
        note += f"\n{proposal.reason[:500]}"
    data = PurchaseOrderIn(
        supplier_id=p.supplier_id, order_date=today(), expected_date=p.expected_date, notes=note, source="agent",
        items=[PurchaseOrderLineIn(item_id=ln.item_id, quantity=ln.quantity, unit_cost=ln.unit_cost) for ln in p.lines],
    )
    po = purchasing.create_purchase_order(db, data, user.id)
    if has_perm(user, "purchase_orders.approve"):  # same rule as the Approve button on a purchase order
        purchasing.approve_purchase_order(db, po, user.id)
        audit.record(db, user, "purchase_order.approve", entity_type="purchase_order", entity_id=po.id,
                     summary=f"Approved {po.po_no} (from {proposal.proposal_no})", source="agent", agent=proposal.agent)
    return "purchase_order", po.id, po.po_no


# ---- price change

def _validate_price(db: Session, p: PriceChangePayload, proposal_id: int | None) -> str:
    item = db.get(MenuItem, p.menu_item_id)
    if item is None:
        raise ProposalError(f"Menu item #{p.menu_item_id} not found")
    if not item.is_active:
        raise ProposalError(f"Menu item '{item.name}' is inactive")
    old, new = Decimal(p.old_price), q2(p.new_price)
    if new == old:
        raise ProposalError(f"'{item.name}' already costs {_money(old):,.2f}")
    if old > 0 and abs(new - old) * 100 / old > MAX_PRICE_CHANGE_PCT:
        raise ProposalError(
            f"A price change may be at most {MAX_PRICE_CHANGE_PCT}% at a time "
            f"({_money(old):,.2f} -> {_money(new):,.2f} is {_money(abs(new - old) * 100 / old)}%)"
        )
    for other in _pending_of_kind(db, "price_change", proposal_id):
        if json.loads(other.payload).get("menu_item_id") == item.id:
            raise ProposalError(f"'{item.name}' already has a pending price proposal {other.proposal_no}")
    return f"Change price of {item.name}: {_money(old):,.2f} -> {_money(new):,.2f}"


def _price_details(db: Session, p: PriceChangePayload) -> dict:
    item = db.get(MenuItem, p.menu_item_id)
    cost = Decimal(item.cost_price or 0) if item else Decimal(0)
    sold_30 = 0
    if item:
        from .models import Order, OrderItem  # local import keeps the module header short

        since = today() - timedelta(days=29)
        sold_30 = int(db.scalar(
            select(func.coalesce(func.sum(OrderItem.quantity), 0))
            .join(Order, Order.id == OrderItem.order_id)
            .where(OrderItem.menu_item_id == item.id, Order.status == "completed", OrderItem.status != "cancelled",
                   func.date(Order.created_at) >= since)
        ) or 0)

    def pct(price) -> float | None:
        return float(q2(cost * 100 / Decimal(price))) if cost > 0 and Decimal(price) > 0 else None

    return {
        "menu_item_id": p.menu_item_id,
        "item_name": item.name if item else f"#{p.menu_item_id}",
        "category_name": item.category.name if item and item.category else "",
        "proposed_from_price": float(p.old_price),
        "current_price": float(item.price) if item else None,
        "new_price": float(p.new_price),
        "change_pct": float(q2((Decimal(p.new_price) - Decimal(p.old_price)) * 100 / Decimal(p.old_price))) if p.old_price else None,
        "cost_price": float(cost),
        "food_cost_pct_now": pct(p.old_price),
        "food_cost_pct_new": pct(p.new_price),
        "qty_sold_30_days": sold_30,
        "price_changed_since": bool(item and q2(item.price) != q2(p.old_price)),
    }


def _execute_price(db: Session, proposal: AgentProposal, p: PriceChangePayload, user: User) -> tuple[str, int, str]:
    item = db.scalars(select(MenuItem).where(MenuItem.id == p.menu_item_id).with_for_update()).first()
    if item is None or not item.is_active:
        raise HTTPException(status_code=400, detail="That menu item no longer exists or is inactive")
    if q2(item.price) != q2(p.old_price):
        raise HTTPException(
            status_code=409,
            detail=f"The price of '{item.name}' was changed to {_money(item.price):,.2f} after this was proposed. Reject it and ask the agent again.",
        )
    old_price = item.price
    item.price = q2(p.new_price)  # the same field the Menu screen's Save changes
    audit.record(db, user, "menu.price_change", entity_type="menu_item", entity_id=item.id,
                 summary=f"{item.name}: {_money(old_price):,.2f} -> {_money(item.price):,.2f} (from {proposal.proposal_no})",
                 before={"price": old_price}, after={"price": item.price}, source="agent", agent=proposal.agent)
    db.flush()
    return "menu_item", item.id, item.name


KINDS: dict[str, Kind] = {
    "reorder": Kind("reorder", "Reorder (purchase order)", "ai.reorder", ReorderPayload,
                    _validate_reorder, _reorder_details, _execute_reorder),
    "price_change": Kind("price_change", "Menu price change", "ai.price_change", PriceChangePayload,
                         _validate_price, _price_details, _execute_price),
}


def kinds_for(user: User) -> list[str]:
    return [k.key for k in KINDS.values() if has_perm(user, k.permission)]


def can_decide(user: User, kind: str) -> bool:
    return kind in kinds_for(user)


def parse_payload(kind: str, data: dict | str) -> BaseModel:
    spec = KINDS[kind]
    try:
        if isinstance(data, str):
            return spec.payload_model.model_validate_json(data)
        return spec.payload_model.model_validate(data)
    except ValidationError as exc:
        msgs = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" if e["loc"] else e["msg"] for e in exc.errors())
        raise ProposalError(f"Invalid {spec.label.lower()} proposal: {msgs}") from None


def _event(proposal: AgentProposal, action: str, user_id: int | None, detail: str = "") -> None:
    proposal.events.append(AgentProposalEvent(action=action, user_id=user_id, detail=detail[:4000]))


# --------------------------------------------------------------------------- lifecycle

def create_proposal(
    db: Session, *, kind: str, payload: dict, reason: str, agent: str, requested_by_id: int | None,
) -> AgentProposal:
    """Store a suggestion for a person to decide on. Changes no business data."""
    if kind not in KINDS:
        raise ProposalError(f"Unknown proposal kind {kind!r}")
    reason = (reason or "").strip()
    if not reason:
        raise ProposalError("Give a short reason the approver can check")
    spec = KINDS[kind]
    parsed = parse_payload(kind, payload)
    title = spec.validate(db, parsed, None)
    proposal = AgentProposal(
        proposal_no="TMP", kind=kind, status="pending", agent=agent[:60], title=title[:200],
        reason=reason[:REASON_MAX], payload=_json(parsed), requested_by_id=requested_by_id,
        decision_note="", result_type="", result_no="",
    )
    db.add(proposal)
    db.flush()
    proposal.proposal_no = f"PRP-{proposal.id:06d}"
    _event(proposal, "created", requested_by_id, f"Suggested by {proposal.agent}")
    db.flush()
    return proposal


def lock_pending(db: Session, proposal_id: int) -> AgentProposal:
    proposal = db.scalars(select(AgentProposal).where(AgentProposal.id == proposal_id).with_for_update()).first()
    if proposal is None:
        raise HTTPException(status_code=404, detail="Proposal not found")
    if proposal.status != "pending":
        raise HTTPException(status_code=400, detail=f"{proposal.proposal_no} is already {proposal.status}")
    return proposal


def _diff(old: BaseModel, new: BaseModel) -> str:
    a, b = old.model_dump(mode="json"), new.model_dump(mode="json")
    return "; ".join(f"{k}: {json.dumps(a.get(k))} -> {json.dumps(b.get(k))}" for k in b if a.get(k) != b.get(k))


def approve(db: Session, proposal_id: int, user: User, note: str = "", changes: dict | None = None) -> AgentProposal:
    """Approve and apply. Runs the normal app logic as `user`. Raises HTTPException if it cannot be applied;
    the caller must roll back then (and may call record_failure), so nothing is half done."""
    proposal = lock_pending(db, proposal_id)
    if not can_decide(user, proposal.kind):
        raise HTTPException(status_code=403, detail="You do not have permission to decide on this proposal")
    spec = KINDS[proposal.kind]
    current = parse_payload(proposal.kind, proposal.payload)
    payload = current
    if changes:
        if proposal.kind == "price_change":  # the approver can only change the new price
            changes = {"new_price": changes.get("new_price", current.new_price)}
        try:
            payload = parse_payload(proposal.kind, {**current.model_dump(), **changes})
            title = spec.validate(db, payload, proposal.id)
        except ProposalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        diff = _diff(current, payload)
        if diff:
            proposal.payload = _json(payload)
            proposal.title = title[:200]
            _event(proposal, "edited", user.id, diff)
    ref_type, ref_id, ref_no = spec.execute(db, proposal, payload, user)
    proposal.status = "approved"
    proposal.decided_by_id = user.id
    proposal.decided_at = _now()
    proposal.decision_note = (note or "").strip()[:1000]
    proposal.result_type, proposal.result_id, proposal.result_no = ref_type, ref_id, ref_no
    _event(proposal, "approved", user.id, f"Applied: {ref_type.replace('_', ' ')} {ref_no}" + (f". Note: {proposal.decision_note}" if proposal.decision_note else ""))
    audit.record(db, user, "proposal.approve", entity_type="proposal", entity_id=proposal.id,
                 summary=f"Approved {proposal.proposal_no}: {proposal.title} -> {ref_type.replace('_', ' ')} {ref_no}",
                 after=json.loads(proposal.payload), source="agent", agent=proposal.agent)
    db.flush()
    return proposal


def record_failure(db: Session, proposal_id: int, user: User, message: str) -> None:
    """After a failed approval was rolled back: note it in the audit trail. The proposal stays pending."""
    proposal = db.get(AgentProposal, proposal_id)
    if proposal is not None and proposal.status == "pending":
        _event(proposal, "approve_failed", user.id, message)
        db.flush()


def reject(db: Session, proposal_id: int, user: User, note: str = "") -> AgentProposal:
    proposal = lock_pending(db, proposal_id)
    if not can_decide(user, proposal.kind):
        raise HTTPException(status_code=403, detail="You do not have permission to decide on this proposal")
    proposal.status = "rejected"
    proposal.decided_by_id = user.id
    proposal.decided_at = _now()
    proposal.decision_note = (note or "").strip()[:1000]
    _event(proposal, "rejected", user.id, proposal.decision_note)
    audit.record(db, user, "proposal.reject", entity_type="proposal", entity_id=proposal.id,
                 summary=f"Rejected {proposal.proposal_no}: {proposal.title}" + (f". Note: {proposal.decision_note}" if proposal.decision_note else ""),
                 source="agent", agent=proposal.agent)
    db.flush()
    return proposal


def details(db: Session, proposal: AgentProposal) -> dict:
    spec = KINDS.get(proposal.kind)
    if spec is None:
        return {}
    return spec.details(db, parse_payload(proposal.kind, proposal.payload))


def pending_item_ids(db: Session) -> dict[int, str]:
    """Inventory item -> pending reorder proposal number, so agents don't suggest the same item twice."""
    out: dict[int, str] = {}
    for p in _pending_of_kind(db, "reorder", None):
        for ln in json.loads(p.payload).get("lines", []):
            out.setdefault(ln["item_id"], p.proposal_no)
    return out


def pending_menu_item_ids(db: Session) -> dict[int, str]:
    return {json.loads(p.payload).get("menu_item_id"): p.proposal_no for p in _pending_of_kind(db, "price_change", None)}
