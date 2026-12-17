"""Purchase orders: raise -> approve -> send -> receive (GRN) against the PO, plus reorder suggestions."""

from datetime import date

import pytest

from tests.conftest import login

TODAY = date.today().isoformat()
BASE = "/api/inventory/purchase-orders"


@pytest.fixture(scope="module")
def po_env(client, admin):
    unit = client.post("/api/inventory/units", headers=admin, json={"name": "PO Litre", "abbreviation": "pol"}).json()
    milk = client.post("/api/inventory/items", headers=admin, json={"name": "PO Milk", "unit_id": unit["id"], "reorder_level": 10}).json()
    oil = client.post("/api/inventory/items", headers=admin, json={"name": "PO Oil", "unit_id": unit["id"], "reorder_level": 4}).json()
    flour = client.post("/api/inventory/items", headers=admin, json={"name": "PO Flour", "unit_id": unit["id"]}).json()
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "PO Dairy Co"}).json()
    for username, role in (("po_store", "storekeeper"), ("po_mgr", "manager"), ("po_cashier", "cashier")):
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username, "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    return {
        "milk": milk, "oil": oil, "flour": flour, "sup": sup,
        "store": login(client, "po_store", "secret123"),
        "mgr": login(client, "po_mgr", "secret123"),
        "cashier": login(client, "po_cashier", "secret123"),
    }


def _item(client, admin, item):
    return client.get(f"/api/inventory/items/{item['id']}", headers=admin).json()


def _new_po(client, headers, env, lines=None, **extra):
    body = {
        "supplier_id": env["sup"]["id"], "order_date": TODAY, "notes": "weekly",
        "items": lines or [
            {"item_id": env["milk"]["id"], "quantity": 10, "unit_cost": 200},
            {"item_id": env["oil"]["id"], "quantity": 5, "unit_cost": 600},
        ],
        **extra,
    }
    return client.post(BASE, headers=headers, json=body)


def test_po_full_lifecycle(client, admin, po_env):
    env = po_env
    milk_before = _item(client, admin, env["milk"])["store_qty"]

    # cashier cannot raise POs
    assert _new_po(client, env["cashier"], env).status_code == 403

    r = _new_po(client, env["store"], env)
    assert r.status_code == 201, r.text
    po = r.json()
    assert po["po_no"].startswith("PO-") and po["status"] == "draft" and po["source"] == "manual"
    assert po["total"] == 5000 and len(po["items"]) == 2
    assert po["items"][0]["remaining_qty"] == 10
    # raising a PO never touches stock
    assert _item(client, admin, env["milk"])["store_qty"] == milk_before

    # drafts are editable
    r = client.put(f"{BASE}/{po['id']}", headers=env["store"], json={
        "supplier_id": env["sup"]["id"], "order_date": TODAY, "expected_date": TODAY,
        "items": [{"item_id": env["milk"]["id"], "quantity": 12, "unit_cost": 200},
                  {"item_id": env["oil"]["id"], "quantity": 5, "unit_cost": 600}],
    })
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 5400 and r.json()["expected_date"] == TODAY

    # cannot receive or send a draft
    assert client.post(f"{BASE}/{po['id']}/send", headers=env["store"]).status_code == 400

    # only manager/admin approve
    assert client.post(f"{BASE}/{po['id']}/approve", headers=env["store"]).status_code == 403
    r = client.post(f"{BASE}/{po['id']}/approve", headers=env["mgr"])
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["approved_by_name"] == "po_mgr"

    # approved POs are locked
    r = client.put(f"{BASE}/{po['id']}", headers=env["mgr"], json={
        "supplier_id": env["sup"]["id"], "order_date": TODAY, "items": [{"item_id": env["milk"]["id"], "quantity": 1, "unit_cost": 1}],
    })
    assert r.status_code == 400

    r = client.post(f"{BASE}/{po['id']}/send", headers=env["store"])
    assert r.status_code == 200 and r.json()["status"] == "sent" and r.json()["sent_at"]

    milk_line, oil_line = po["items"][0]["id"], po["items"][1]["id"]
    # milk line id changed after edit -> re-read
    po = client.get(f"{BASE}/{po['id']}", headers=env["store"]).json()
    milk_line = next(l["id"] for l in po["items"] if l["item_id"] == env["milk"]["id"])
    oil_line = next(l["id"] for l in po["items"] if l["item_id"] == env["oil"]["id"])

    # receiving more than ordered is refused
    r = client.post(f"{BASE}/{po['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "items": [{"po_item_id": milk_line, "accepted_qty": 13}],
    })
    assert r.status_code == 400

    # first delivery: 8 milk arrive, 1 damaged -> 7 accepted; oil all 5 but at a higher price
    r = client.post(f"{BASE}/{po['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "invoice_no": "INV-1", "paid_amount": 1000,
        "items": [
            {"po_item_id": milk_line, "accepted_qty": 7, "rejected_qty": 1, "reject_reason": "damaged"},
            {"po_item_id": oil_line, "accepted_qty": 5, "unit_cost": 660},
        ],
    })
    assert r.status_code == 201, r.text
    grn = r.json()
    assert grn["purchase_no"].startswith("PUR-") and grn["purchase_order_no"] == po["po_no"]
    assert grn["total"] == 7 * 200 + 5 * 660 and grn["paid_amount"] == 1000
    milk_grn = next(l for l in grn["items"] if l["item_id"] == env["milk"]["id"])
    assert milk_grn["quantity"] == 7 and milk_grn["rejected_qty"] == 1 and milk_grn["expected_qty"] == 12
    assert set(milk_grn["flags"]) == {"short", "rejected"}
    oil_grn = next(l for l in grn["items"] if l["item_id"] == env["oil"]["id"])
    assert oil_grn["flags"] == ["price_up"]

    # only accepted goods enter stock
    assert _item(client, admin, env["milk"])["store_qty"] == milk_before + 7

    po = client.get(f"{BASE}/{po['id']}", headers=env["store"]).json()
    assert po["status"] == "partially_received"
    milk = next(l for l in po["items"] if l["id"] == milk_line)
    assert milk["received_qty"] == 7 and milk["rejected_qty"] == 1 and milk["remaining_qty"] == 5
    assert len(po["receipts"]) == 1 and po["receipts"][0]["purchase_no"] == grn["purchase_no"]
    assert po["received_value"] == grn["total"]

    # a PO with receipts cannot be cancelled
    assert client.post(f"{BASE}/{po['id']}/cancel", headers=env["mgr"], json={"reason": "x"}).status_code == 400

    # cancelling the GRN rolls the PO back
    r = client.post(f"/api/inventory/purchases/{grn['id']}/cancel", headers=env["store"], json={"reason": "wrong invoice"})
    assert r.status_code == 200, r.text
    po = client.get(f"{BASE}/{po['id']}", headers=env["store"]).json()
    assert po["status"] == "sent" and all(l["received_qty"] == 0 for l in po["items"])
    assert _item(client, admin, env["milk"])["store_qty"] == milk_before

    # receive everything in one go -> received
    r = client.post(f"{BASE}/{po['id']}/receive", headers=env["store"], json={
        "received_date": TODAY,
        "items": [{"po_item_id": milk_line, "accepted_qty": 12}, {"po_item_id": oil_line, "accepted_qty": 5}],
    })
    assert r.status_code == 201, r.text
    assert r.json()["items"][0]["flags"] == []
    po = client.get(f"{BASE}/{po['id']}", headers=env["store"]).json()
    assert po["status"] == "received" and po["closed_at"]

    # nothing left to receive
    r = client.post(f"{BASE}/{po['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "items": [{"po_item_id": milk_line, "accepted_qty": 1}],
    })
    assert r.status_code == 400

    # listing / filters
    rows = client.get(BASE, headers=env["store"], params={"status": "received", "supplier_id": env["sup"]["id"]}).json()
    assert any(p["id"] == po["id"] for p in rows)
    grns = client.get("/api/inventory/purchases", headers=env["store"]).json()
    assert any(g["purchase_order_no"] == po["po_no"] for g in grns)


def test_po_cancel_and_short_close(client, admin, po_env):
    env = po_env
    draft = _new_po(client, env["store"], env).json()
    # storekeeper may cancel their own draft
    r = client.post(f"{BASE}/{draft['id']}/cancel", headers=env["store"], json={"reason": "duplicate"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"

    po = _new_po(client, env["mgr"], env).json()
    client.post(f"{BASE}/{po['id']}/approve", headers=env["mgr"])
    # storekeeper cannot cancel an approved PO
    assert client.post(f"{BASE}/{po['id']}/cancel", headers=env["store"], json={"reason": "x"}).status_code == 403
    # close is only for partly received POs
    assert client.post(f"{BASE}/{po['id']}/close", headers=env["mgr"], json={"reason": "x"}).status_code == 400

    milk_line = po["items"][0]["id"]
    r = client.post(f"{BASE}/{po['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "items": [{"po_item_id": milk_line, "accepted_qty": 4}],
    })
    assert r.status_code == 201, r.text
    assert client.post(f"{BASE}/{po['id']}/close", headers=env["store"], json={"reason": "x"}).status_code == 403
    r = client.post(f"{BASE}/{po['id']}/close", headers=env["mgr"], json={"reason": "supplier out of stock"})
    assert r.status_code == 200 and r.json()["status"] == "closed"
    assert "supplier out of stock" in r.json()["notes"]

    # at least one line must actually arrive or be rejected
    po2 = _new_po(client, env["mgr"], env).json()
    client.post(f"{BASE}/{po2['id']}/approve", headers=env["mgr"])
    r = client.post(f"{BASE}/{po2['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "items": [{"po_item_id": po2["items"][0]["id"], "accepted_qty": 0}],
    })
    assert r.status_code == 400
    # a line from another PO is refused
    r = client.post(f"{BASE}/{po2['id']}/receive", headers=env["store"], json={
        "received_date": TODAY, "items": [{"po_item_id": milk_line, "accepted_qty": 1}],
    })
    assert r.status_code == 400


def test_validation(client, admin, po_env):
    env = po_env
    # duplicate item lines are refused
    r = _new_po(client, env["store"], env, lines=[
        {"item_id": env["milk"]["id"], "quantity": 1, "unit_cost": 1},
        {"item_id": env["milk"]["id"], "quantity": 2, "unit_cost": 1},
    ])
    assert r.status_code == 400
    # inactive supplier refused
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "PO Gone Ltd", "is_active": False}).json()
    r = client.post(BASE, headers=env["store"], json={
        "supplier_id": sup["id"], "order_date": TODAY, "items": [{"item_id": env["milk"]["id"], "quantity": 1, "unit_cost": 1}],
    })
    assert r.status_code == 400
    assert client.get(f"{BASE}/999999", headers=env["store"]).status_code == 404


def test_reorder_suggestions_account_for_open_pos(client, admin, po_env):
    env = po_env
    flour = env["flour"]
    client.put(f"/api/inventory/items/{flour['id']}", headers=admin, json={"name": "PO Flour", "unit_id": flour["unit_id"], "reorder_level": 10})
    client.post("/api/inventory/purchases", headers=admin, json={
        "supplier_id": env["sup"]["id"], "purchase_date": TODAY,
        "items": [{"item_id": flour["id"], "quantity": 2, "unit_cost": 90}],
    })
    sugg = {s["item_id"]: s for s in client.get(f"{BASE}/reorder-suggestions", headers=env["store"]).json()}
    s = sugg[flour["id"]]
    assert s["store_qty"] == 2 and s["reorder_level"] == 10 and s["on_order"] == 0
    assert s["suggested_qty"] == 18 and s["last_purchase_price"] == 90 and s["last_supplier_id"] == env["sup"]["id"]

    r = _new_po(client, env["store"], env, lines=[{"item_id": flour["id"], "quantity": 15, "unit_cost": 90}], source="reorder")
    assert r.status_code == 201 and r.json()["source"] == "reorder"
    po = r.json()
    # drafts don't count as on order yet
    s = {x["item_id"]: x for x in client.get(f"{BASE}/reorder-suggestions", headers=env["store"]).json()}[flour["id"]]
    assert s["on_order"] == 0
    client.post(f"{BASE}/{po['id']}/approve", headers=admin)
    s = {x["item_id"]: x for x in client.get(f"{BASE}/reorder-suggestions", headers=env["store"]).json()}[flour["id"]]
    assert s["on_order"] == 15 and s["suggested_qty"] == 3

    # the reorder report shows the on-order quantity too
    rep = client.get("/api/reports/reorder", headers=admin).json()
    row = next(r for r in rep["rows"] if r["item"] == "PO Flour")
    assert row["on_order"] == 15 and row["suggested"] == 3


def test_supplier_and_item_with_po_history_soft_delete(client, admin, po_env):
    env = po_env
    unit_id = env["milk"]["unit_id"]
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "PO Only Supplier"}).json()
    item = client.post("/api/inventory/items", headers=admin, json={"name": "PO Only Item", "unit_id": unit_id}).json()
    r = client.post(BASE, headers=admin, json={
        "supplier_id": sup["id"], "order_date": TODAY, "items": [{"item_id": item["id"], "quantity": 1, "unit_cost": 1}],
    })
    assert r.status_code == 201
    assert client.delete(f"/api/inventory/suppliers/{sup['id']}", headers=admin).status_code == 204
    assert client.delete(f"/api/inventory/items/{item['id']}", headers=admin).status_code == 204
    all_sups = {s["id"]: s for s in client.get("/api/inventory/suppliers", headers=admin, params={"include_inactive": True}).json()}
    assert all_sups[sup["id"]]["is_active"] is False
    assert client.get(f"/api/inventory/items/{item['id']}", headers=admin).json()["is_active"] is False
