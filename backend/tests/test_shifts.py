"""Cash shifts: open with a float, cash in / out, blind close with a count, manager review, refunds."""

import pytest

from tests.conftest import login

BASE = "/api/shifts"


@pytest.fixture(scope="module")
def sh_env(client, admin, setup_data):
    users = (("sh_cash", "cashier"), ("sh_cash2", "cashier"), ("sh_mgr", "manager"), ("sh_waiter", "waiter"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username, "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    cat = client.post("/api/expenses/categories", headers=admin, json={"name": "Till supplies"}).json()
    return {
        "d": setup_data, "cat": cat,
        **{u: login(client, u, "secret123") for u, _ in users},
    }


def _takeaway(client, headers, d, qty=2):
    r = client.post("/api/orders", headers=headers, json={
        "order_type": "takeaway", "items": [{"menu_item_id": d["burger"]["id"], "quantity": qty}],
    })
    assert r.status_code == 201, r.text
    return r.json()


def _set_settings(client, admin, **changes):
    s = client.get("/api/settings", headers=admin).json()
    s.update(changes)
    r = client.put("/api/settings", headers=admin, json=s)
    assert r.status_code == 200, r.text
    return r.json()


def test_shift_full_cycle(client, admin, sh_env):
    env, cash, mgr = sh_env, sh_env["sh_cash"], sh_env["sh_mgr"]

    assert client.get(f"{BASE}/current", headers=cash).json() is None
    assert client.post(f"{BASE}/open", headers=env["sh_waiter"], json={"opening_float": 100}).status_code == 403

    r = client.post(f"{BASE}/open", headers=cash, json={"opening_float": 1000, "notes": "morning"})
    assert r.status_code == 201, r.text
    shift = r.json()
    assert shift["shift_no"].startswith("SH-") and shift["status"] == "open"
    # blind close is on by default: the cashier does not see what the drawer should hold
    assert shift["expected_hidden"] is True and shift["expected_cash"] is None and shift["cash_sales"] is None
    assert client.post(f"{BASE}/open", headers=cash, json={"opening_float": 5}).status_code == 400

    # takeaway 2 x 500 + 10% tax = 1100, paid 600 cash + 500 card by the cashier
    order = _takeaway(client, cash, env["d"])
    r = client.post(f"/api/orders/{order['id']}/complete", headers=cash, json={"payments": [
        {"method": "cash", "amount": 600}, {"method": "card", "amount": 500, "reference": "1234"},
    ]})
    assert r.status_code == 200, r.text
    assert all(p["shift_id"] == shift["id"] for p in r.json()["payments"])

    mv = f"{BASE}/{shift['id']}/movements"
    assert client.post(mv, headers=cash, json={"movement_type": "pay_in", "amount": 200, "reason": "Change from safe"}).status_code == 201
    r = client.post(mv, headers=cash, json={"movement_type": "pay_out", "amount": 150, "reason": "Ice", "expense_category_id": env["cat"]["id"]})
    assert r.status_code == 201, r.text
    pay_out = r.json()["movements"][-1]
    assert pay_out["expense_id"] is not None
    expenses = client.get("/api/expenses", headers=admin).json()
    exp = next(e for e in expenses if e["id"] == pay_out["expense_id"])
    assert exp["amount"] == 150 and exp["payment_method"] == "cash"
    assert client.post(mv, headers=cash, json={"movement_type": "drop", "amount": 500, "reason": "To safe"}).status_code == 201
    # cannot take out more than the drawer should hold (1000 + 600 + 200 - 150 - 500 = 1150)
    r = client.post(mv, headers=cash, json={"movement_type": "drop", "amount": 2000, "reason": "Too much"})
    assert r.status_code == 400 and "1150" in r.json()["detail"]
    # someone else cannot move cash in this shift (managers can)
    assert client.post(mv, headers=env["sh_cash2"], json={"movement_type": "pay_in", "amount": 1, "reason": "x"}).status_code == 403
    assert client.get(f"{BASE}/{shift['id']}", headers=env["sh_cash2"]).status_code == 403

    live = client.get(f"{BASE}/{shift['id']}", headers=mgr).json()
    assert live["expected_cash"] == 1150 and live["cash_sales"] == 600 and live["card_sales"] == 500
    assert live["pay_ins"] == 200 and live["pay_outs"] == 150 and live["drops"] == 500
    assert live["order_count"] == 1 and live["payment_count"] == 2 and live["total_sales"] == 1100

    # count: 2 x 500 + 1 x 100 + 4 x 10 = 1140 -> 10 short; tolerance is 0 so a note is needed
    close = f"{BASE}/{shift['id']}/close"
    notes = [{"value": 500, "count": 2}, {"value": 100, "count": 1}, {"value": 10, "count": 4}]
    r = client.post(close, headers=cash, json={"denominations": notes})
    assert r.status_code == 400 and "note" in r.json()["detail"]
    r = client.post(close, headers=cash, json={"denominations": notes, "counted_cash": 1200, "notes": "x"})
    assert r.status_code == 400  # typed total does not match the notes and coins
    r = client.post(close, headers=cash, json={"denominations": notes, "notes": "Gave 10 extra change"})
    assert r.status_code == 200, r.text
    closed = r.json()
    assert closed["status"] == "closed" and closed["counted_cash"] == 1140 and closed["expected_cash"] == 1150
    assert closed["variance"] == -10 and closed["over_tolerance"] is True
    assert len(closed["denominations"]) == 3
    assert client.get(f"{BASE}/current", headers=cash).json() is None
    assert client.post(mv, headers=cash, json={"movement_type": "pay_in", "amount": 1, "reason": "late"}).status_code == 400
    assert client.post(close, headers=cash, json={"counted_cash": 1}).status_code == 400

    # review: managers only, and a note is needed because the shift was short
    review = f"{BASE}/{shift['id']}/review"
    assert client.post(review, headers=cash, json={}).status_code == 403
    assert client.post(review, headers=mgr, json={}).status_code == 400
    r = client.post(review, headers=mgr, json={"notes": "Checked, small change error"})
    assert r.status_code == 200 and r.json()["status"] == "reviewed" and r.json()["reviewed_by_name"] == "sh_mgr"
    assert client.post(review, headers=mgr, json={"notes": "again"}).status_code == 400

    # lists: cashiers see only their own shifts
    mine = client.get(BASE, headers=cash).json()
    assert [s["id"] for s in mine] == [shift["id"]]
    assert any(s["id"] == shift["id"] for s in client.get(BASE, headers=mgr, params={"status": "reviewed"}).json())

    rep = client.get("/api/reports/shift-closings", headers=mgr).json()
    row = next(r for r in rep["rows"] if r["shift_no"] == shift["shift_no"])
    assert row["expected_cash"] == 1150 and row["counted_cash"] == 1140 and row["variance"] == -10 and row["flag"] == "Check"
    assert client.get("/api/reports/shift-closings", headers=cash).status_code == 403


def test_payments_without_shift_and_required_setting(client, admin, sh_env):
    env, cash2, mgr = sh_env, sh_env["sh_cash2"], sh_env["sh_mgr"]

    # shifts are optional by default: a payment without an open shift still works, unlinked
    order = _takeaway(client, cash2, env["d"], qty=1)
    r = client.post(f"/api/orders/{order['id']}/complete", headers=cash2, json={"payments": [{"method": "cash", "amount": 550}]})
    assert r.status_code == 200, r.text
    assert r.json()["payments"][0]["shift_id"] is None

    _set_settings(client, admin, require_open_shift=True)
    try:
        order = _takeaway(client, cash2, env["d"], qty=1)
        r = client.post(f"/api/orders/{order['id']}/payments", headers=cash2, json={"method": "cash", "amount": 550})
        assert r.status_code == 400 and "shift" in r.json()["detail"]
        shift = client.post(f"{BASE}/open", headers=cash2, json={"opening_float": 0}).json()
        r = client.post(f"/api/orders/{order['id']}/complete", headers=cash2, json={"payments": [{"method": "cash", "amount": 550}]})
        assert r.status_code == 200, r.text
        r = client.post(f"{BASE}/{shift['id']}/close", headers=cash2, json={"counted_cash": 550})
        assert r.status_code == 200 and r.json()["variance"] == 0 and r.json()["over_tolerance"] is False

        # the order is reopened after the shift closed and the cash given back
        assert client.post(f"/api/orders/{order['id']}/reopen", headers=mgr).status_code == 200
        pay_id = client.get(f"/api/orders/{order['id']}", headers=mgr).json()["payments"][0]["id"]
        r = client.delete(f"/api/orders/{order['id']}/payments/{pay_id}", headers=mgr)
        assert r.status_code == 400 and "closed" in r.json()["detail"]  # manager has no shift of their own yet
        mshift = client.post(f"{BASE}/open", headers=mgr, json={"opening_float": 1000}).json()
        assert mshift["expected_cash"] == 1000  # managers always see the expected cash
        r = client.delete(f"/api/orders/{order['id']}/payments/{pay_id}", headers=mgr)
        assert r.status_code == 200, r.text
        assert client.post(f"/api/orders/{order['id']}/cancel", headers=mgr, json={"reason": "Customer left"}).status_code == 200

        mlive = client.get(f"{BASE}/{mshift['id']}", headers=mgr).json()
        assert mlive["cash_refunds"] == 550 and mlive["expected_cash"] == 450
        assert mlive["movements"][0]["movement_type"] == "refund" and mlive["movements"][0]["ref_no"] == order["order_no"]
        # the closed shift keeps its frozen figures
        old = client.get(f"{BASE}/{shift['id']}", headers=mgr).json()
        assert old["cash_sales"] == 550 and old["expected_cash"] == 550

        # a manager cannot sign off their own shift; an admin can
        client.post(f"{BASE}/{mshift['id']}/close", headers=mgr, json={"counted_cash": 450})
        assert client.post(f"{BASE}/{mshift['id']}/review", headers=mgr, json={}).status_code == 403
        assert client.post(f"{BASE}/{mshift['id']}/review", headers=admin, json={}).status_code == 200
    finally:
        _set_settings(client, admin, require_open_shift=False)
