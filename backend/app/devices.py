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



# --------------------------------------------------------------------------- receipts and shift reports
#
# The POS asks the server to print a receipt or an X/Z shift report on the network receipt printer.
# Unlike KOTs this happens in the request, so the till learns at once whether it printed and can fall
# back to the browser's print dialog when there is no network printer or it can't be reached.

def receipt_printer(db: Session, device_id: int | None = None) -> Device | None:
    """The network receipt printer to use: the one asked for, else the first active one by name."""
    stmt = select(Device).where(Device.kind == "receipt_printer", Device.is_active.is_(True), Device.connection == "network")
    if device_id is not None:
        stmt = stmt.where(Device.id == device_id)
    for d in db.scalars(stmt.order_by(Device.name, Device.id)).all():
        if is_network(d):
            return d
    return None


def _amt(v) -> str:
    return f"{float(v or 0):,.2f}"


def _row(left: str, right: str, width: int) -> bytes:
    """`left` on the left and `right` flush right; a long `left` wraps and `right` sits on its last line."""
    room = max(8, width - len(right) - 1)
    parts = textwrap.wrap(left, width=room) or [""]
    out = b"".join(_txt(p) + b"\n" for p in parts[:-1])
    return out + _txt(parts[-1].ljust(width - len(right)) + right + "\n")


def _rule(width: int, ch: str = "-") -> bytes:
    return _txt(ch * width + "\n")


def _header(settings, width: int) -> bytes:
    out = INIT + CENTER + BOLD_ON + BIG + _lines(settings.restaurant_name or "Restaurant", width // 2) + NORMAL + BOLD_OFF
    if settings.address:
        out += _lines(settings.address, width)
    if settings.phone:
        out += _lines(f"Tel: {settings.phone}", width)
    return out


def _local(dt: datetime | None) -> str:
    return dt.astimezone(TZ).strftime("%d %b %Y %H:%M") if dt else "-"


def _rate(v) -> str:
    return f"{float(v or 0):g}"


def receipt_bytes(order: Order, settings, paper_width: int, open_drawer: bool = False) -> bytes:
    """An ESC/POS customer receipt (or unpaid bill) laid out like the browser receipt page."""
    w = columns(paper_width)
    out = _header(settings, w) + _rule(w)
    out += BOLD_ON + _txt("SALES RECEIPT\n" if order.status == "completed" else "BILL (UNPAID)\n") + BOLD_OFF + LEFT
    out += _lines(f"Order: {order.order_no}", w) + _lines(f"Date: {_local(order.created_at)}", w)
    kind = {"dine_in": "Dine-in", "takeaway": "Takeaway", "delivery": "Delivery"}.get(order.order_type, order.order_type.title())
    out += _lines(f"Type: {kind}" + (f" - Table {order.table.name}" if order.table else ""), w)
    if order.order_type == "dine_in":
        out += _lines(f"Guests: {order.guests}", w)
    if order.customer_name:
        out += _lines(f"Customer: {order.customer_name}", w)
    if order.customer_phone:
        out += _lines(f"Phone: {order.customer_phone}", w)
    if order.delivery_address:
        out += _lines(f"Address: {order.delivery_address}", w)
    if order.created_by:
        out += _lines(f"Served by: {order.created_by.full_name}", w)
    out += _rule(w) + _row("Item", "Amount", w) + _rule(w)

    # identical lines fired in separate KOTs are printed once, as on the browser receipt
    grouped: dict[tuple, dict] = {}
    for i in order.items:
        if i.status == "cancelled":
            continue
        mods = tuple((m.group_name, m.option_name, m.price) for m in i.modifiers)
        key = (i.menu_item_id, i.unit_price, mods)
        g = grouped.setdefault(key, {"name": i.name, "mods": mods, "unit": i.unit_price, "qty": 0, "total": 0})
        g["qty"] += i.quantity
        g["total"] += i.line_total
    for g in grouped.values():
        out += _row(f"{g['qty']} x {g['name']}", _amt(g["total"]), w)
        for _group, option, price in g["mods"]:
            out += _lines(f"+ {option}" + (f" ({_amt(price)})" if price else ""), w, "    ")
        if g["qty"] > 1:
            out += _txt(f"    @ {_amt(g['unit'])}\n")

    out += _rule(w) + _row("Subtotal", _amt(order.subtotal), w)
    if order.discount_amount and order.discount_amount > 0:
        label = f"Discount ({_rate(order.discount_value)}%)" if order.discount_type == "percent" else "Discount"
        out += _row(label, "-" + _amt(order.discount_amount), w)
    if order.service_charge and order.service_charge > 0:
        out += _row(f"Service ({_rate(settings.service_charge_rate)}%)", _amt(order.service_charge), w)
    if order.tax_amount and order.tax_amount > 0:
        out += _row(f"Tax ({_rate(settings.tax_rate)}%)", _amt(order.tax_amount), w)
    if order.delivery_fee and order.delivery_fee > 0:
        out += _row("Delivery fee", _amt(order.delivery_fee), w)
    out += _rule(w, "=") + BOLD_ON + _row("TOTAL", f"{settings.currency} {_amt(order.total)}".strip(), w) + BOLD_OFF
    for p in order.payments:
        out += _row(f"Paid ({p.method.title()})", _amt(p.amount), w)
    due = (order.total or 0) - (order.paid_amount or 0)
    if due > 0:
        out += BOLD_ON + _row("Balance due", _amt(due), w) + BOLD_OFF
    out += _rule(w)
    if settings.receipt_footer:
        out += CENTER + _lines(settings.receipt_footer, w) + LEFT
    out += CUT
    if open_drawer:
        out += DRAWER
    return out


def shift_report_bytes(s: dict, settings, paper_width: int) -> bytes:
    """An ESC/POS X report (shift still open) or Z report (closed), from shifts.shift_summary()."""
    w = columns(paper_width)
    hidden = "hidden"

    def money_or_hidden(v) -> str:
        return hidden if v is None else _amt(v)

    is_open = s["status"] == "open"
    out = INIT + CENTER + BOLD_ON + BIG + _lines(settings.restaurant_name or "Restaurant", w // 2) + NORMAL
    out += _rule(w) + _txt("SHIFT X REPORT (OPEN)\n" if is_open else "SHIFT CLOSING (Z) REPORT\n") + BOLD_OFF + LEFT
    out += _lines(f"Shift: {s['shift_no']}", w) + _lines(f"Cashier: {s['user_name']}", w)
    out += _lines(f"Opened: {_local(s['opened_at'])}", w)
    if s.get("closed_at"):
        by = s.get("closed_by_name")
        out += _lines(f"Closed: {_local(s['closed_at'])}" + (f" by {by}" if by and by != s["user_name"] else ""), w)
    if not is_open:
        out += _lines(f"Status: {s['status'].upper()}", w)
    out += _txt(f"Printed: {_local(now())}\n")

    out += _rule(w) + BOLD_ON + _txt("Sales taken\n") + BOLD_OFF
    out += _row("Cash", money_or_hidden(s["cash_sales"]), w) + _row("Card", _amt(s["card_sales"]), w)
    out += _row("Online", _amt(s["online_sales"]), w)
    out += BOLD_ON + _row("Total", money_or_hidden(s["total_sales"]), w) + BOLD_OFF
    out += _row("Payments / orders", f"{s['payment_count']} / {s['order_count']}", w)
    out += _row("Discounts given", _amt(s["discount_total"]), w)
    out += _row(f"Voided items ({s['void_count']})", _amt(s["void_value"]), w)

    out += _rule(w) + BOLD_ON + _txt("Cash drawer\n") + BOLD_OFF
    out += _row("Opening float", _amt(s["opening_float"]), w)
    out += _row("+ Cash sales", money_or_hidden(s["cash_sales"]), w) + _row("+ Pay-ins", _amt(s["pay_ins"]), w)
    out += _row("- Pay-outs", _amt(s["pay_outs"]), w) + _row("- Drops to safe", _amt(s["drops"]), w)
    out += _row("- Cash refunds", _amt(s["cash_refunds"]), w) + _rule(w)
    out += BOLD_ON + _row("Expected cash", money_or_hidden(s["expected_cash"]), w)
    if s.get("counted_cash") is not None:
        out += _row("Counted cash", _amt(s["counted_cash"]), w)
    v = s.get("variance")
    if v is not None:
        out += _row("OVER" if v > 0 else "SHORT" if v < 0 else "Balanced", _amt(v), w)
    out += BOLD_OFF
    if s.get("over_tolerance"):
        out += CENTER + BOLD_ON + _lines("** OUTSIDE ALLOWED DIFFERENCE **", w) + BOLD_OFF + LEFT

    if s.get("denominations"):
        out += _rule(w) + BOLD_ON + _txt("Count\n") + BOLD_OFF
        for d in s["denominations"]:
            out += _row(f"{_amt(d['value'])} x {d['count']}", _amt(d["value"] * d["count"]), w)
    if s.get("movements"):
        labels = {"pay_in": "Pay-in", "pay_out": "Pay-out", "drop": "Drop to safe", "refund": "Cash refund"}
        out += _rule(w) + BOLD_ON + _txt("Cash in / out\n") + BOLD_OFF
        for m in s["movements"]:
            when = m["created_at"].astimezone(TZ).strftime("%H:%M") if m.get("created_at") else ""
            label = labels.get(m["movement_type"], m["movement_type"].replace("_", " ").title())
            out += _row(f"{label} {when}", _amt(m["amount"]), w)
            if m.get("reason"):
                out += _lines(m["reason"], w, "  ")

    notes = [("Opening note", s.get("opening_notes")), ("Closing note", s.get("closing_notes")), ("Review", s.get("review_notes"))]
    if any(n for _, n in notes):
        out += _rule(w)
        for label, n in notes:
            if n:
                out += _lines(f"{label}: {n}", w)
    if s.get("reviewed_by_name"):
        out += _lines(f"Reviewed by {s['reviewed_by_name']}, {_local(s.get('reviewed_at'))}", w)
    out += _rule(w) + _txt("\n") + _row("Cashier ________", "Manager ________", w)
    return out + CUT


def print_on(d: Device, data: bytes, copies: int = 1, drawer: bytes = b"") -> str:
    """Send a job (and its copies) to a network printer and keep the result on the device.
    `drawer` (the cash drawer pulse) goes with the first copy only. Returns "" or an error."""
    err = ""
    for n in range(max(1, copies)):
        err = send_raw(d.host, default_port(d), data + (drawer if n == 0 else b""))
        if err:
            break
    record_result(d, err)
    return err
