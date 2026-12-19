"""Receipts and X/Z shift reports printed on the network receipt printer (ESC/POS over raw TCP), tested
against a fake printer listening on localhost. No real printer is involved."""

import pytest

from app import devices as svc
from tests.conftest import login
from tests.test_devices import FakePrinter, closed_port


@pytest.fixture(scope="module")
def pr(client, admin, setup_data):
    users = {}
    for username, role in (("pr_mgr", "manager"), ("pr_cash", "cashier"), ("pr_cook", "kitchen")):
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username.title(), "password": "secret123", "role": role})
        assert r.status_code in (200, 201), r.text
        users[username] = login(client, username, "secret123")
    printer = FakePrinter()
    yield {**users, "d": setup_data, "printer": printer}
    printer.close()
    for d in client.get("/api/devices", headers=admin).json():  # leave no devices behind
        client.delete(f"/api/devices/{d['id']}", headers=admin)


def _device(client, h, **fields):
    body = {"name": "Counter", "kind": "receipt_printer", "connection": "network", "host": "127.0.0.1", **fields}
    r = client.post("/api/devices", headers=h, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _order(client, h, d, burgers=2, fries=1):
    r = client.post("/api/orders", headers=h, json={
        "order_type": "takeaway", "customer_name": "Ali",
        "items": [{"menu_item_id": d["burger"]["id"], "quantity": burgers}, {"menu_item_id": d["fries"]["id"], "quantity": fries}],
    })
    assert r.status_code == 201, r.text
    return r.json()


def _pay(client, h, order, method="cash"):
    r = client.post(f"/api/orders/{order['id']}/complete", headers=h, json={"payments": [{"method": method, "amount": order["total"]}]})
    assert r.status_code == 200, r.text
    return r.json()


def _wait_jobs(printer, n, timeout=3.0):
    import time
    end = time.time() + timeout
    while len(printer.jobs) < n and time.time() < end:
        time.sleep(0.02)
    return printer.jobs


def _text(job: bytes) -> str:
    return job.decode("cp437")


def _printed_lines(job: bytes) -> list[str]:
    """The text lines of a job with the ESC/POS commands taken out."""
    import re
    clean = re.sub(rb"\x1bp...|\x1b@|\x1b[aE!].|\x1d!.|\x1dV..", b"", job, flags=re.S)
    return clean.decode("cp437").split("\n")


# --------------------------------------------------------------------------- layout (no printer)

def test_row_keeps_amount_flush_right_and_wraps_long_names():
    assert svc._row("Subtotal", "1,200.00", 48) == svc._txt("Subtotal" + " " * 32 + "1,200.00\n")
    long = svc._row("2 x Chicken Tikka Boti Special Platter With Extra Raita", "2,400.00", 32).decode("cp437")
    lines = long.rstrip("\n").split("\n")
    assert len(lines) > 1 and all(len(ln) <= 32 for ln in lines) and lines[-1].endswith("2,400.00")


# --------------------------------------------------------------------------- no printer set up

def test_no_printer_means_browser_printing(client, pr):
    d = pr["d"]
    assert client.get("/api/printing/receipt-printer", headers=pr["pr_cash"]).json() == {
        "available": False, "device_id": None, "name": "", "paper_width": 80}
    order = _order(client, pr["pr_cash"], d)
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={})
    assert r.status_code == 200 and r.json()["printed"] is False and r.json()["reason"] == "no_printer"
    # a USB receipt printer can't be reached from the server, so it doesn't count
    _device(client, pr["pr_mgr"], name="USB till", connection="usb", host="")
    assert client.get("/api/printing/receipt-printer", headers=pr["pr_cash"]).json()["available"] is False
    assert client.get("/api/printing/receipt-printer").status_code == 401


# --------------------------------------------------------------------------- receipts

def test_receipt_prints_with_copies_and_opens_drawer_once(client, admin, pr):
    p, d = pr["printer"], pr["d"]
    dev = _device(client, pr["pr_mgr"], name="A Counter", port=p.port, copies=2, open_drawer=True)
    info = client.get("/api/printing/receipt-printer", headers=pr["pr_cash"]).json()
    assert info == {"available": True, "device_id": dev["id"], "name": "A Counter", "paper_width": 80}

    order = _pay(client, pr["pr_cash"], _order(client, pr["pr_cash"], d))
    p.jobs.clear()
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={"open_drawer": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["printed"] is True and out["drawer_opened"] is True and out["device_name"] == "A Counter"
    jobs = _wait_jobs(p, 2)
    assert len(jobs) == 2
    assert jobs[0].endswith(svc.CUT + svc.DRAWER) and jobs[1].endswith(svc.CUT)  # the drawer opens once
    text = _text(jobs[0])
    for part in ("Test Resto", "SALES RECEIPT", order["order_no"], "2 x Burger", "1 x Fries", "TOTAL", "Paid (Cash)", "Customer: Ali"):
        assert part in text, part
    assert f"{order['total']:,.2f}" in text
    assert all(len(ln) <= 48 for ln in _printed_lines(jobs[0]))
    # the kick is in the audit log; the device shows as online
    audit = client.get("/api/audit", headers=admin, params={"action": "drawer.open"}).json()["items"]
    assert any(a["entity_id"] == str(order["id"]) for a in audit)
    dev_now = next(x for x in client.get("/api/devices", headers=pr["pr_mgr"]).json() if x["id"] == dev["id"])
    assert dev_now["status"] == "online"

    # a reprint never opens the drawer, even if asked by someone who can't take payments
    p.jobs.clear()
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cook"], json={"open_drawer": True})
    assert r.json()["printed"] is True and r.json()["drawer_opened"] is False
    assert all(not j.endswith(svc.DRAWER) for j in _wait_jobs(p, 2))
    p.jobs.clear()
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={})
    assert r.json()["drawer_opened"] is False
    assert all(not j.endswith(svc.DRAWER) for j in _wait_jobs(p, 2))


def test_card_payment_and_unpaid_bill_never_open_drawer(client, pr):
    p, d = pr["printer"], pr["d"]
    card = _pay(client, pr["pr_cash"], _order(client, pr["pr_cash"], d, burgers=1, fries=0), method="card")
    p.jobs.clear()
    r = client.post(f"/api/orders/{card['id']}/print-receipt", headers=pr["pr_cash"], json={"open_drawer": True})
    assert r.json()["printed"] is True and r.json()["drawer_opened"] is False
    assert "Paid (Card)" in _text(_wait_jobs(p, 1)[0])

    bill = _order(client, pr["pr_cash"], d, burgers=1, fries=2)
    p.jobs.clear()
    r = client.post(f"/api/orders/{bill['id']}/print-receipt", headers=pr["pr_cash"], json={"open_drawer": True})
    assert r.json()["drawer_opened"] is False
    text = _text(_wait_jobs(p, 1)[0])
    assert "BILL (UNPAID)" in text and "Balance due" in text and "2 x Fries" in text


def test_cancelled_and_unknown(client, pr):
    d = pr["d"]
    order = _order(client, pr["pr_mgr"], d)
    r = client.post(f"/api/orders/{order['id']}/cancel", headers=pr["pr_mgr"], json={"reason": "test"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_mgr"], json={})
    assert r.status_code == 400
    assert client.post("/api/orders/999999/print-receipt", headers=pr["pr_mgr"], json={}).status_code == 404
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_mgr"], json={"device_id": 999999})
    assert r.status_code in (400, 404)


def test_chosen_printer_58mm_and_unreachable_printer(client, pr):
    p, d = pr["printer"], pr["d"]
    narrow = _device(client, pr["pr_mgr"], name="B Bar", port=p.port, paper_width=58)
    order = _order(client, pr["pr_cash"], d)
    p.jobs.clear()
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={"device_id": narrow["id"]})
    assert r.json()["printed"] is True and r.json()["device_name"] == "B Bar"
    job = _wait_jobs(p, 1)[0]
    assert all(len(ln) <= 32 for ln in _printed_lines(job))

    dead = _device(client, pr["pr_mgr"], name="C Dead", port=closed_port())
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={"device_id": dead["id"]})
    out = r.json()
    assert r.status_code == 200 and out["printed"] is False and out["reason"] == "error" and out["error"]
    dev_now = next(x for x in client.get("/api/devices", headers=pr["pr_mgr"]).json() if x["id"] == dead["id"])
    assert dev_now["status"] == "offline" and dev_now["last_error"]

    # a switched-off printer is never picked
    r = client.put(f"/api/devices/{dead['id']}", headers=pr["pr_mgr"], json={
        "name": "C Dead", "kind": "receipt_printer", "connection": "network", "host": "127.0.0.1",
        "port": dead["port"], "is_active": False})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/orders/{order['id']}/print-receipt", headers=pr["pr_cash"], json={"device_id": dead["id"]})
    assert r.status_code == 404


# --------------------------------------------------------------------------- shift reports

def test_shift_x_and_z_reports(client, pr):
    p, d, cash = pr["printer"], pr["d"], pr["pr_cash"]
    r = client.post("/api/shifts/open", headers=cash, json={"opening_float": 2000})
    assert r.status_code == 201, r.text
    shift = r.json()
    _pay(client, cash, _order(client, cash, d, burgers=1, fries=0))

    p.jobs.clear()
    r = client.post(f"/api/shifts/{shift['id']}/print", headers=cash, json={})
    assert r.status_code == 200 and r.json()["printed"] is True, r.text
    x = _text(_wait_jobs(p, 1)[0])
    assert "SHIFT X REPORT (OPEN)" in x and shift["shift_no"] in x and "2,000.00" in x
    # blind close is on: the cashier's X report hides expected cash, like the screen does
    assert "hidden" in x
    assert not p.jobs[0].endswith(svc.DRAWER)

    # the kitchen can't print a till shift; a manager sees the expected figure
    assert client.post(f"/api/shifts/{shift['id']}/print", headers=pr["pr_cook"], json={}).status_code == 403
    p.jobs.clear()
    assert client.post(f"/api/shifts/{shift['id']}/print", headers=pr["pr_mgr"], json={}).json()["printed"] is True
    assert "hidden" not in _text(_wait_jobs(p, 1)[0])

    current = client.get(f"/api/shifts/{shift['id']}", headers=pr["pr_mgr"]).json()
    r = client.post(f"/api/shifts/{shift['id']}/close", headers=cash, json={
        "counted_cash": current["expected_cash"], "denominations": [], "notes": ""})
    assert r.status_code == 200, r.text
    p.jobs.clear()
    assert client.post(f"/api/shifts/{shift['id']}/print", headers=cash, json={}).json()["printed"] is True
    z = _text(_wait_jobs(p, 1)[0])
    assert "SHIFT CLOSING (Z) REPORT" in z and "Counted cash" in z and "Balanced" in z
    assert all(len(ln) <= 48 for ln in _printed_lines(p.jobs[0]))
