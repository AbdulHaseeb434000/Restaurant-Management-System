"""Online ordering: customer chats (web and WhatsApp), rate limits, and what happens around the agent.

    handle_message(channel, key, text, ...)   one customer message in, the agent's reply out
    purge_old_chats(db)                       deletes chats idle longer than CHAT_TTL (raw chat text)

The agent itself is app.customer_agent. Staff accept or reject the resulting orders through
app.routers.online_orders; nothing a customer does reaches the kitchen on its own.

Rate limits are kept in memory (one app process, as the app runs today), per chat, per web visitor's IP
address and per WhatsApp number; the number of orders per phone is checked in the database
(customer_agent.MAX_PENDING_PER_PHONE / MAX_ORDERS_PER_PHONE_DAY).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import customer_agent as ca
from .database import SessionLocal
from .online_models import OnlineChat, OnlineOrder

log = logging.getLogger("uvicorn.error")

CHAT_TTL = timedelta(hours=2)  # a chat (and its text) is deleted this long after its last message
MAX_MESSAGES_PER_CHAT = 60
# (limit, window in seconds)
LIMIT_CHAT = (12, 60)  # messages per chat per minute
LIMIT_CHAT_10M = (30, 600)
LIMIT_IP = (60, 600)  # web messages per IP address per 10 minutes
LIMIT_NEW_CHAT_IP = (10, 3600)  # new web chats per IP address per hour
LIMIT_WHATSAPP = (30, 600)  # messages per WhatsApp number per 10 minutes


class RateLimiter:
    """Sliding-window counters in memory. `hit` records an event and says whether it is within the limit."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: tuple[int, int]) -> bool:
        count, window = limit
        now = time.monotonic()
        with self._lock:
            q = self._events.setdefault(key, deque())
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= count:
                return False
            q.append(now)
            if len(self._events) > 50_000:  # forget idle keys
                for k in [k for k, v in self._events.items() if not v or v[-1] <= now - 3600][:10_000]:
                    self._events.pop(k, None)
            return True

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


limiter = RateLimiter()
_locks: dict[str, asyncio.Lock] = {}  # one message at a time per chat


def _lock(key_hash: str) -> asyncio.Lock:
    if len(_locks) > 10_000:
        for k in [k for k, v in _locks.items() if not v.locked()][:5_000]:
            _locks.pop(k, None)
    return _locks.setdefault(key_hash, asyncio.Lock())


def key_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_web_token() -> str:
    return secrets.token_urlsafe(32)


def now() -> datetime:
    return datetime.now(timezone.utc)


class ChatClosed(Exception):
    """Online ordering is off (or no AI provider is set up)."""


class ChatNotFound(Exception):
    """Unknown or expired web chat token."""


class RateLimited(Exception):
    pass


# --------------------------------------------------------------------------- chats

def purge_old_chats(db: Session) -> int:
    n = db.execute(delete(OnlineChat).where(OnlineChat.last_message_at < now() - CHAT_TTL)).rowcount or 0
    db.commit()
    return n


def is_open(db: Session) -> bool:
    return ca.online_settings(db).enabled and ca.configured()


def start_web_chat(ip: str) -> str:
    """A new web chat; returns its token (only its hash is stored)."""
    with SessionLocal() as db:
        if not is_open(db):
            raise ChatClosed()
        if not limiter.hit(f"newchat:{ip}", LIMIT_NEW_CHAT_IP):
            raise RateLimited()
        purge_old_chats(db)
        token = new_web_token()
        db.add(OnlineChat(channel="web", key_hash=key_hash(f"web:{token}"), status="open",
                          state=json.dumps(ca.new_state()), history="[]", message_count=0))
        db.commit()
        return token


def web_chat(db: Session, token: str) -> OnlineChat:
    chat = db.scalar(select(OnlineChat).where(OnlineChat.key_hash == key_hash(f"web:{token or ''}")))
    if chat is None or chat.last_message_at < now() - CHAT_TTL:
        raise ChatNotFound()
    return chat


@dataclass
class Reply:
    text: str
    outcome: str
    cart: dict | None = None
    order: dict | None = None


def order_status(o: OnlineOrder | None) -> dict | None:
    if o is None:
        return None
    return {"ref": o.ref, "status": o.status, "reject_reason": o.reject_reason or "",
            "total": float(o.total), "order_type": o.order_type}


async def handle_message(channel: str, raw_key: str, text: str, *, ip: str = "", wa_id: str = "") -> Reply:
    """One customer message. `raw_key` is the web token, or the WhatsApp id for WhatsApp."""
    text = (text or "").strip()
    kh = key_hash(f"{channel}:{raw_key}")
    rate_keys = [(f"chat:{kh}", LIMIT_CHAT), (f"chat10:{kh}", LIMIT_CHAT_10M)]
    rate_keys.append((f"ip:{ip}", LIMIT_IP) if channel == "web" else (f"wa:{wa_id}", LIMIT_WHATSAPP))
    async with _lock(kh):
        def load():
            with SessionLocal() as db:
                os_ = ca.online_settings(db)
                db.commit()
                if not (os_.enabled and ca.configured()):
                    raise ChatClosed()
                if not all(limiter.hit(k, lim) for k, lim in rate_keys):
                    raise RateLimited()
                if channel == "web":
                    chat = web_chat(db, raw_key)
                else:
                    chat = db.scalar(select(OnlineChat).where(OnlineChat.key_hash == kh))
                    if chat is not None and chat.last_message_at < now() - CHAT_TTL:
                        db.delete(chat)
                        db.flush()
                        chat = None
                    if chat is None:
                        chat = OnlineChat(channel=channel, key_hash=kh, status="open",
                                          state=json.dumps(ca.new_state(wa_id)), history="[]", message_count=0)
                        db.add(chat)
                        db.commit()
                done_order = order_status(chat.online_order) if chat.status == "submitted" else None
                return os_, chat.id, chat.status, chat.state, chat.history, chat.message_count, done_order

        os_, chat_id, status, raw_state, raw_history, count, done_order = await asyncio.to_thread(load)

        if status == "submitted":
            if channel == "web":
                return Reply(f"Your order {done_order['ref'] if done_order else ''} has already been sent. "
                             "To order something else, start a new chat.", "closed", order=done_order)
            raw_state, raw_history, count = json.dumps(ca.new_state(wa_id)), "[]", 0  # same number, new order
        if count >= MAX_MESSAGES_PER_CHAT:
            raise RateLimited()
        if not text:
            return Reply("Please type your message.", "empty")

        state = ca.load_state(raw_state, wa_id)
        try:
            history = [m for m in json.loads(raw_history or "[]") if isinstance(m, dict)]
        except ValueError:
            history = []
        ctx = ca.CustomerContext(channel=channel, os=os_, state=state, turn=count + 1, message=text[:ca.MAX_MESSAGE * 2],
                                 wa_id=wa_id)
        reply, outcome = await ca.reply_to(ctx, history)

        def save() -> tuple[dict | None, dict | None]:
            with SessionLocal() as db:
                chat = db.get(OnlineChat, chat_id)
                if chat is None:  # purged meanwhile
                    return None, None
                chat.last_message_at = now()
                if outcome == "error":
                    db.commit()
                    return None, None
                chat.message_count = count + 1
                if ctx.submitted:
                    # order placed: keep only the link to it, drop the conversation and the cart
                    chat.status = "submitted"
                    chat.online_order_id = ctx.submitted["id"]
                    chat.state = "{}"
                    chat.history = "[]"
                    db.commit()
                    return None, order_status(db.get(OnlineOrder, ctx.submitted["id"]))
                chat.status = "open"
                chat.online_order_id = None
                chat.state = json.dumps(state)
                hist = [*history, {"role": "user", "content": text[:600]}, {"role": "assistant", "content": reply[:1500]}]
                chat.history = json.dumps(hist[-ca.MAX_HISTORY:], ensure_ascii=False)
                cart = ca.cart_view(db, state, os_) if state["lines"] else None
                db.commit()
                return cart, None

        cart, order = await asyncio.to_thread(save)
        return Reply(reply, outcome, cart=cart, order=order)


def web_order_status(token: str) -> dict:
    with SessionLocal() as db:
        chat = web_chat(db, token)
        return {"status": chat.status, "order": order_status(chat.online_order)}


# --------------------------------------------------------------------------- telling customers about staff decisions

def decision_message(o: OnlineOrder, restaurant: str) -> str:
    if o.status == "accepted":
        when = "Your food is being prepared." if o.order_type == "takeaway" else "Your food is being prepared for delivery."
        return f"Good news: {restaurant} accepted your order {o.ref}. {when} Shukriya!"
    reason = f" Reason: {o.reject_reason}." if o.reject_reason else ""
    return f"Sorry, {restaurant} couldn't accept your order {o.ref}.{reason} Please call us if you have any questions."


# Meta re-sends a webhook it thinks failed; remember recent message ids so a message is answered once.
_seen: "OrderedDict[str, None]" = OrderedDict()
_seen_lock = threading.Lock()


def first_time(message_id: str) -> bool:
    with _seen_lock:
        if message_id in _seen:
            return False
        _seen[message_id] = None
        while len(_seen) > 2000:
            _seen.popitem(last=False)
        return True
