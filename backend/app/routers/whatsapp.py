"""WhatsApp webhook (Meta WhatsApp Cloud API). Not found unless WhatsApp is configured; see app/whatsapp.py."""

import json
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .. import online_orders as svc
from .. import whatsapp

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])
log = logging.getLogger("uvicorn.error")

NOT_TEXT = "Sorry, I can only read text messages. Please type your order. / Meharbani kar ke apna order likh kar bhejein."
CLOSED = "Sorry, we're not taking orders on WhatsApp right now. Please call the restaurant."
TOO_FAST = "You're sending messages too quickly. Please wait a few minutes."


def _require_configured() -> None:
    if not whatsapp.configured():
        raise HTTPException(status_code=404, detail="Not Found")


@router.get("/webhook", response_class=PlainTextResponse)
def verify(hub_mode: str = Query(default="", alias="hub.mode"),
           hub_verify_token: str = Query(default="", alias="hub.verify_token"),
           hub_challenge: str = Query(default="", alias="hub.challenge", max_length=200)):
    _require_configured()
    import hmac

    from ..config import settings

    if hub_mode == "subscribe" and hmac.compare_digest(hub_verify_token, settings.whatsapp_verify_token):
        return hub_challenge
    raise HTTPException(status_code=403, detail="Verification failed")


async def answer(message: dict) -> None:
    """Run the agent for one WhatsApp message and send its reply (in the background, after Meta got its 200)."""
    wa_id = message["wa_id"]
    if not message["text"].strip():
        await whatsapp.send_text(wa_id, NOT_TEXT)
        return
    try:
        r = await svc.handle_message("whatsapp", wa_id, message["text"], wa_id=wa_id)
        text = r.text
    except svc.ChatClosed:
        text = CLOSED
    except svc.RateLimited:
        text = TOO_FAST
    except Exception:
        log.exception("WhatsApp message failed")
        return
    await whatsapp.send_text(wa_id, text)


@router.post("/webhook")
async def receive(request: Request, background: BackgroundTasks):
    _require_configured()
    body = await request.body()
    if not whatsapp.signature_ok(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=403, detail="Bad signature")
    try:
        payload = json.loads(body or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Bad JSON")
    for m in whatsapp.parse_messages(payload):
        if m["wa_id"] and svc.first_time(m["id"]):
            background.add_task(answer, m)
    return {"status": "ok"}
