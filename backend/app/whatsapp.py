"""WhatsApp adapter (Meta WhatsApp Cloud API): customers order by WhatsApp with the same Customer Ordering Agent.

Off unless WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_VERIFY_TOKEN and WHATSAPP_APP_SECRET are
all set in the server's .env, and online ordering is switched on in Settings. Setup steps are in the README.

    GET  /api/whatsapp/webhook   Meta's one-time check (hub.verify_token must match WHATSAPP_VERIFY_TOKEN)
    POST /api/whatsapp/webhook   incoming messages; refused unless X-Hub-Signature-256 is the HMAC-SHA256 of
                                 the exact request body with WHATSAPP_APP_SECRET
"""

from __future__ import annotations

import hashlib
import hmac
import logging

import httpx

from .config import settings

log = logging.getLogger("uvicorn.error")

GRAPH = "https://graph.facebook.com"
MAX_REPLY = 4000  # WhatsApp text messages can be up to 4096 characters


def configured() -> bool:
    return all(v.strip() for v in (settings.whatsapp_access_token, settings.whatsapp_phone_number_id,
                                   settings.whatsapp_verify_token, settings.whatsapp_app_secret))


def signature_ok(body: bytes, header: str | None) -> bool:
    """Meta signs each webhook with the app secret: X-Hub-Signature-256: sha256=<hex HMAC of the raw body>."""
    secret = settings.whatsapp_app_secret.strip()
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header[len("sha256="):].strip().lower())


def parse_messages(payload: dict) -> list[dict]:
    """Incoming customer messages in a webhook payload: [{id, wa_id, type, text}]. Status updates
    (sent / delivered / read) carry no messages and give an empty list."""
    out: list[dict] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return out
    for entry in payload.get("entry") or []:
        for change in (entry or {}).get("changes") or []:
            value = (change or {}).get("value") or {}
            if (value.get("metadata") or {}).get("phone_number_id", settings.whatsapp_phone_number_id) != settings.whatsapp_phone_number_id:
                continue  # meant for another number on the same app
            for m in value.get("messages") or []:
                if not isinstance(m, dict) or not m.get("id") or not m.get("from"):
                    continue
                kind = m.get("type", "")
                text = ""
                if kind == "text":
                    text = ((m.get("text") or {}).get("body") or "")
                elif kind == "button":
                    text = ((m.get("button") or {}).get("text") or "")
                elif kind == "interactive":
                    inter = m.get("interactive") or {}
                    text = ((inter.get("button_reply") or inter.get("list_reply") or {}).get("title") or "")
                out.append({"id": str(m["id"]), "wa_id": "".join(ch for ch in str(m["from"]) if ch.isdigit())[:20],
                            "type": kind, "text": str(text)})
    return out


async def send_text(to: str, text: str) -> bool:
    """Send a text message to a WhatsApp number. Never raises; returns whether Meta accepted it."""
    if not configured() or not to:
        return False
    url = f"{GRAPH}/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}/messages"
    body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "text",
            "text": {"preview_url": False, "body": text[:MAX_REPLY]}}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(url, json=body, headers={"Authorization": f"Bearer {settings.whatsapp_access_token}"})
        if r.status_code >= 300:
            log.warning("WhatsApp send failed: HTTP %s", r.status_code)
            return False
        return True
    except Exception:
        log.exception("WhatsApp send failed")
        return False
