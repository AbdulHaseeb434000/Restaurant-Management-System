"""Device manager logic: online status, station routing, pairing and ESC/POS printing over the network.

Printing is plain ESC/POS sent to the printer's raw TCP port (9100 on almost every network receipt and
kitchen printer), so no driver or extra package is needed. USB, Bluetooth and browser-connected devices
can't be reached from the server: they are listed for setup, but their status is "not monitored".

KOTs are printed in a background thread after the order is saved, so a printer that is off or out of
paper never slows down or blocks the POS; the error is kept on the device for the Devices screen.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import socket
import textwrap
import threading
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .database import SessionLocal
from .device_models import DEVICE_KINDS, Device, KitchenStation, StationCategory
from .models import MenuItem, Order, OrderItem
from .utils import TZ, get_app_settings

log = logging.getLogger("uvicorn.error")

PRINTER_PORT = 9100
PAIRING_MINUTES = 10
KDS_ONLINE_SECONDS = 90  # the KDS polls every 10 s; a screen silent for longer is offline
CHECK_FRESH_MINUTES = 10  # a network check older than this no longer proves the device is online
PROBE_TIMEOUT = 2.0
PRINT_TIMEOUT = 5.0
# Tests set this to True to print in the request thread instead of a background thread.
PRINT_INLINE = False


def now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- status

def default_port(d: Device) -> int | None:
    if d.port:
        return d.port
    return PRINTER_PORT if d.kind in ("receipt_printer", "kitchen_printer") else None


def is_network(d: Device) -> bool:
    return d.connection == "network" and bool(d.host.strip()) and default_port(d) is not None


def status_of(d: Device, at: datetime | None = None) -> str:
    """online | offline | unknown | not_paired | not_monitored | disabled"""
    at = at or now()
    if not d.is_active:
        return "disabled"
    if d.kind == "kds_screen":
        if not d.token_hash:
            return "not_paired"
        fresh = d.last_seen_at and at - d.last_seen_at <= timedelta(seconds=KDS_ONLINE_SECONDS)
        return "online" if fresh else "offline"
    if not is_network(d):
        return "not_monitored"
    if not d.last_checked_at:
        return "unknown"
    if d.last_status == "error":
        return "offline"
    if at - d.last_checked_at <= timedelta(minutes=CHECK_FRESH_MINUTES):
        return "online"
    return "unknown"


def probe(host: str, port: int, timeout: float = PROBE_TIMEOUT) -> str:
    """Open and close a TCP connection. Returns "" when reachable, else a short error."""
    try:
        with socket.create_connection((host.strip(), port), timeout=timeout):
            return ""
    except socket.timeout:
        return f"No answer from {host}:{port} (timed out)"
    except OSError as exc:
        return f"Can't reach {host}:{port}: {exc.strerror or exc}"


def record_result(d: Device, error: str, contacted: bool = True) -> None:
    t = now()
    d.last_checked_at = t
    d.last_status = "error" if error else "ok"
    d.last_error = error[:255]
    if not error and contacted:
        d.last_seen_at = t


def check_devices(devices: Iterable[Device]) -> None:
    """Check every network device at once (each with a short timeout) and store the results."""
    targets = [d for d in devices if d.is_active and is_network(d)]
    if not targets:
        return
    with ThreadPoolExecutor(max_workers=min(16, len(targets))) as pool:
        errors = list(pool.map(lambda d: probe(d.host, default_port(d)), targets))
    for d, err in zip(targets, errors):
        record_result(d, err)


# --------------------------------------------------------------------------- pairing

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_pairing_code(db: Session) -> str:
    while True:
        code = f"{secrets.randbelow(1_000_000):06d}"
        if db.scalar(select(Device.id).where(Device.pairing_code == code)) is None:
            return code


def device_for_token(db: Session, token: str | None) -> Device | None:
    """The active, paired KDS screen that holds this token (None if unknown or unpaired)."""
    if not token:
        return None
    d = db.scalar(select(Device).where(Device.token_hash == hash_token(token.strip())))
    return d if d and d.is_active and d.kind == "kds_screen" else None


# --------------------------------------------------------------------------- routing

def item_stations(db: Session) -> dict[int, int | None]:
    """menu_item_id -> station_id (None when its category has no active station)."""
    rows = db.execute(
        select(MenuItem.id, StationCategory.station_id)
        .outerjoin(StationCategory, StationCategory.category_id == MenuItem.category_id)
        .outerjoin(KitchenStation, KitchenStation.id == StationCategory.station_id)
        .where((StationCategory.station_id.is_(None)) | (KitchenStation.is_active.is_(True)))
    ).all()
    out: dict[int, int | None] = {}
    for item_id, station_id in rows:
        out[item_id] = station_id
    return out


def routes_to(device_station_ids: Iterable[int], item_station: int | None) -> bool:
    """A device with no stations takes everything; items with no station go to every device."""
    ids = set(device_station_ids)
    return not ids or item_station is None or item_station in ids


# --------------------------------------------------------------------------- ESC/POS

ESC, GS = b"\x1b", b"\x1d"
INIT = ESC + b"@"
CENTER, LEFT = ESC + b"a\x01", ESC + b"a\x00"
BOLD_ON, BOLD_OFF = ESC + b"E\x01", ESC + b"E\x00"
BIG, NORMAL = GS + b"!\x11", GS + b"!\x00"
CUT = GS + b"V\x42\x03"  # feed 3 lines, then partial cut
DRAWER = ESC + b"p\x00\x19\xfa"  # pulse pin 2: opens a cash drawer wired to the printer


def columns(paper_width: int) -> int:
    return 32 if paper_width and paper_width <= 58 else 48


def _txt(s: str) -> bytes:
    return s.encode("cp437", errors="replace")


def _lines(text: str, width: int, indent: str = "") -> bytes:
    out = b""
    for para in (text or "").splitlines() or [""]:
        for ln in textwrap.wrap(para, width=width, initial_indent=indent, subsequent_indent=indent + "  ") or [indent]:
            out += _txt(ln) + b"\n"
    return out


def kot_bytes(order: Order, kot_no: int, items: list[OrderItem], station_names: list[str], paper_width: int) -> bytes:
    w = columns(paper_width)
    where = f"Table {order.table.name}" if order.table else order.order_type.replace("_", " ").title()
    sent = next((i.sent_at for i in items if i.sent_at), None) or now()
    out = INIT + CENTER + BIG + _txt(f"KOT #{kot_no}\n") + NORMAL
    if station_names:
        out += BOLD_ON + _txt(" / ".join(station_names).upper()[:w] + "\n") + BOLD_OFF
    out += BIG + _txt(f"{where}\n"[: w // 2 + 1]) + NORMAL + LEFT
    out += _txt(f"{order.order_no}  {sent.astimezone(TZ).strftime('%d %b %H:%M')}\n")
    if order.customer_name:
        out += _lines(order.customer_name, w)
    out += _txt("-" * w + "\n")
    for i in items:
        out += BOLD_ON + _lines(f"{i.quantity} x {i.name}", w) + BOLD_OFF
        for m in i.modifiers:
            out += _lines(f"+ {m.option_name}", w, "    ")
        if i.notes:
            out += _lines(f"** {i.notes}", w, "    ")
    out += _txt("-" * w + "\n")
    if order.notes:
        out += _lines(f"Note: {order.notes}", w)
    return out + CUT


def test_page_bytes(d: Device, restaurant: str) -> bytes:
    w = columns(d.paper_width)
    out = INIT + CENTER + BIG + _txt("TEST PRINT\n") + NORMAL + _lines(restaurant, w) + LEFT
    out += _txt("-" * w + "\n")
    out += _lines(f"Printer: {d.name}", w) + _lines(f"Type: {DEVICE_KINDS.get(d.kind, d.kind)}", w)
    out += _txt(f"Paper: {d.paper_width} mm ({w} characters)\n")
    out += _txt(f"Time: {now().astimezone(TZ).strftime('%d %b %Y %H:%M')}\n")
    out += _txt(("1234567890" * 5)[:w] + "\n")
    out += _txt("-" * w + "\n") + CENTER + _txt("If you can read this, the printer works.\n"[:w + 1])
    out += CUT
    if d.kind == "receipt_printer" and d.open_drawer:
        out += DRAWER
    return out


def send_raw(host: str, port: int, data: bytes, timeout: float = PRINT_TIMEOUT) -> str:
    """Send bytes to a raw-TCP printer. Returns "" on success, else a short error."""
    try:
        with socket.create_connection((host.strip(), port), timeout=timeout) as s:
            s.sendall(data)
        return ""
    except socket.timeout:
        return f"Printer {host}:{port} did not answer (timed out)"
    except OSError as exc:
        return f"Can't print to {host}:{port}: {exc.strerror or exc}"


def test_device(db: Session, d: Device) -> str:
    """Print a test page (network printers) or just check the connection (other network devices)."""
    if not is_network(d):
        raise ValueError("Only network devices can be tested from the server")
    if d.kind in ("receipt_printer", "kitchen_printer"):
        restaurant = get_app_settings(db).restaurant_name or "Restaurant"
        err = send_raw(d.host, default_port(d), test_page_bytes(d, restaurant))
    else:
        err = probe(d.host, default_port(d))
    record_result(d, err)
    return err


# --------------------------------------------------------------------------- KOT printing

def print_kot(order_id: int, kot_no: int) -> dict[int, str]:
    """Print one KOT on every active network kitchen printer, each getting only its stations' items.
    Returns {device_id: error ("" = printed)} for the printers that had something to print."""
    results: dict[int, str] = {}
    with SessionLocal() as db:
        printers = db.scalars(
            select(Device).where(Device.kind == "kitchen_printer", Device.is_active.is_(True), Device.connection == "network")
        ).all()
        printers = [p for p in printers if is_network(p)]
        if not printers:
            return results
        order = db.scalar(
            select(Order).where(Order.id == order_id)
            .options(selectinload(Order.items).selectinload(OrderItem.modifiers), selectinload(Order.table))
        )
        if order is None:
            return results
        items = [i for i in order.items if i.kot_no == kot_no and i.status != "cancelled"]
        stations = item_stations(db)
        names = {s.id: s.name for s in db.scalars(select(KitchenStation)).all()}
        for p in printers:
            mine = [i for i in items if routes_to(p.station_ids, stations.get(i.menu_item_id))]
            if not mine:
                continue
            station_names = sorted({names[s] for i in mine if (s := stations.get(i.menu_item_id)) in names})
            data = kot_bytes(order, kot_no, mine, station_names, p.paper_width)
            err = ""
            for _ in range(max(1, p.copies)):
                err = send_raw(p.host, default_port(p), data)
                if err:
                    break
            record_result(p, err)
            results[p.id] = err
            if err:
                log.warning("KOT #%s of %s not printed on %s: %s", kot_no, order.order_no, p.name, err)
        db.commit()
    return results


def dispatch_kot(order_id: int, kot_no: int | None) -> None:
    """Called after an order with a new KOT is committed. Never raises."""
    if not kot_no:
        return
    try:
        with SessionLocal() as db:
            has_printer = db.scalar(
                select(Device.id).where(
                    Device.kind == "kitchen_printer", Device.is_active.is_(True), Device.connection == "network"
                ).limit(1)
            )
        if not has_printer:
            return
        if PRINT_INLINE:
            print_kot(order_id, kot_no)
        else:
            threading.Thread(target=_print_safely, args=(order_id, kot_no), daemon=True).start()
    except Exception:  # printing must never break taking an order
        log.exception("Could not start KOT printing")


def _print_safely(order_id: int, kot_no: int) -> None:
    try:
        print_kot(order_id, kot_no)
    except Exception:
        log.exception("KOT printing failed")

