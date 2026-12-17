"""Client for the calculation sandbox (the separate `sandbox` container in Docker Compose).

The backend posts pandas code plus report rows it has already read; the sandbox runs the code in a
locked, throw-away process and returns the answer. The sandbox has no database access and no
internet, so nothing here can be used to reach data the analyst's read-only tools didn't fetch.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import httpx

from .config import settings


def sandbox_enabled() -> bool:
    return bool(settings.sandbox_url.strip())


def _default(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, date):
        return v.isoformat()
    return str(v)


# Tests swap this for an in-process transport; None means a normal network connection.
transport: httpx.AsyncBaseTransport | None = None


async def run_in_sandbox(code: str, tables: dict[str, dict]) -> dict:
    """Run `code` over `tables` ({name: {columns, rows}}). Always returns a dict with "ok"."""
    url = settings.sandbox_url.rstrip("/") + "/run"
    headers = {"Content-Type": "application/json"}
    if settings.sandbox_token:
        headers["X-Sandbox-Token"] = settings.sandbox_token
    body = json.dumps({"code": code, "tables": tables}, default=_default, ensure_ascii=False).encode()
    try:
        async with httpx.AsyncClient(timeout=settings.sandbox_timeout_seconds, transport=transport, trust_env=False) as client:
            resp = await client.post(url, content=body, headers=headers)
    except httpx.TimeoutException:
        return {"ok": False, "error": "The calculation sandbox did not answer in time."}
    except httpx.HTTPError:
        return {"ok": False, "error": "The calculation sandbox could not be reached. Is the sandbox container running?"}
    try:
        data = resp.json()
    except ValueError:
        data = None
    if resp.status_code == 200 and isinstance(data, dict) and "ok" in data:
        return data
    detail = data.get("error") if isinstance(data, dict) else None
    return {"ok": False, "error": detail or f"The calculation sandbox answered with HTTP {resp.status_code}."}
