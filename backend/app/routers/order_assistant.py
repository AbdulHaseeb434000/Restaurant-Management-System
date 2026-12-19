"""AI Order Assistant API: read an order pasted from WhatsApp or a phone note into a draft POS cart.

Only reads: the cashier reviews the returned draft and places the order through the normal POS flow.
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import analyst, order_assistant
from ..config import settings
from ..models import User
from ..security import require_permission
from .analyst import _friendly_error

router = APIRouter(prefix="/api/order-assistant", tags=["order assistant"])

_user = require_permission(order_assistant.PERMISSION)


class ReadIn(BaseModel):
    text: str = Field(min_length=1, max_length=order_assistant.MAX_TEXT)
    # the order type currently selected on the POS; used when the text doesn't say
    order_type: Literal["dine_in", "takeaway", "delivery"] | None = None
    # adding to an order that already exists: its type stays, items are checked against it
    existing_order: bool = False


class ModifierOut(BaseModel):
    group_name: str
    option_name: str
    price: float


class LineOut(BaseModel):
    source_text: str
    menu_item_id: int
    name: str
    quantity: int
    option_ids: list[int]
    modifiers: list[ModifierOut]
    unit_price: float
    notes: str
    unsure: bool
    unsure_reason: str


class CandidateOut(BaseModel):
    menu_item_id: int
    name: str
    price: float


class UnmatchedOut(BaseModel):
    source_text: str
    reason: str
    candidates: list[CandidateOut]


class ReadOut(BaseModel):
    order_type: Literal["dine_in", "takeaway", "delivery"] | None
    order_type_guessed: bool
    customer_name: str
    customer_phone: str
    delivery_address: str
    known_customer: bool
    order_notes: str
    lines: list[LineOut]
    unmatched: list[UnmatchedOut]


@router.get("/status")
def status(_: User = Depends(_user)):
    return {"configured": order_assistant.configured(), "model": settings.analyst_model}


@router.post("/read", response_model=ReadOut)
async def read(body: ReadIn, user: User = Depends(_user)):
    if not order_assistant.configured():
        raise HTTPException(status_code=503, detail=analyst.NOT_CONFIGURED.format(what="The AI Order Assistant is"))
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="Paste the order text first")
    try:
        return await order_assistant.read_order(user, text, body.order_type, body.existing_order)
    except order_assistant.NoDraft as exc:
        raise HTTPException(
            status_code=502,
            detail="The AI could not read that text as an order. Check it, or add the items by hand.",
        ) from exc
    except Exception as exc:  # provider / agent failures become a readable message
        from agents.exceptions import MaxTurnsExceeded

        if isinstance(exc, MaxTurnsExceeded):
            raise HTTPException(
                status_code=502, detail="That text needed too many steps to read. Paste a shorter part, or add the items by hand.",
            ) from exc
        raise HTTPException(
            status_code=502, detail=_friendly_error(exc).replace("AI Business Analyst", "AI Order Assistant"),
        ) from exc
