"""Public web chat for customers (no staff login). Off unless online ordering is switched on in Settings.

    GET  /api/public/order/status        is ordering open, restaurant name, order types, opening hours
    POST /api/public/order/chat          start a chat -> {token}; the page keeps the token (X-Chat-Token)
    POST /api/public/order/chat/message  {message} -> the agent's reply, the cart and the order once placed
    GET  /api/public/order/chat/order    the placed order's status (pending / accepted / rejected)

Nothing here needs or accepts a staff token, and nothing returns another customer's data.
"""

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import customer_agent as ca
from .. import online_orders as svc
from ..database import get_db

router = APIRouter(prefix="/api/public/order", tags=["public ordering"])

CLOSED = "Online ordering is closed right now. Please call the restaurant."
EXPIRED = "This chat has ended. Start a new chat to order."
TOO_FAST = "You're sending messages too quickly. Please wait a few minutes and try again."


def client_ip(request: Request) -> str:
    """The visitor's address: Next.js (the app's front end) adds it as the last X-Forwarded-For entry."""
    fwd = request.headers.get("x-forwarded-for", "")
    last = fwd.split(",")[-1].strip() if fwd else ""
    return last or (request.client.host if request.client else "unknown")


@router.get("/status")
def status(db: Session = Depends(get_db)):
    os_ = ca.online_settings(db)
    db.commit()
    is_open = os_.enabled and ca.configured() and bool(os_.order_types)
    return {
        "open": is_open,
        "restaurant_name": os_.restaurant,
        "order_types": os_.order_types if is_open else [],
        "opening_hours": os_.opening_hours,
        "phone": os_.phone,
        "currency": os_.currency,
    }


@router.post("/chat", status_code=201)
def start_chat(request: Request):
    try:
        return {"token": svc.start_web_chat(client_ip(request))}
    except svc.ChatClosed:
        raise HTTPException(status_code=403, detail=CLOSED)
    except svc.RateLimited:
        raise HTTPException(status_code=429, detail=TOO_FAST)


class MessageIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


@router.post("/chat/message")
async def send_message(body: MessageIn, request: Request, x_chat_token: str = Header(default="", max_length=200)):
    if not x_chat_token:
        raise HTTPException(status_code=401, detail=EXPIRED)
    try:
        r = await svc.handle_message("web", x_chat_token, body.message, ip=client_ip(request))
    except svc.ChatClosed:
        raise HTTPException(status_code=403, detail=CLOSED)
    except svc.ChatNotFound:
        raise HTTPException(status_code=410, detail=EXPIRED)
    except svc.RateLimited:
        raise HTTPException(status_code=429, detail=TOO_FAST)
    return {"reply": r.text, "cart": r.cart, "order": r.order}


@router.get("/chat/order")
def chat_order(x_chat_token: str = Header(default="", max_length=200)):
    try:
        return svc.web_order_status(x_chat_token)
    except svc.ChatNotFound:
        raise HTTPException(status_code=410, detail=EXPIRED)
