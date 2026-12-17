"""Approval agents: agents only create proposals; a person approves (running the normal app logic) or rejects.
Uses a scripted model, so no OpenAI key is needed."""

import json
from datetime import date

import pytest
from agents.testing import ScriptedModel, assistant_message, function_call
from sqlalchemy import func, select

from app import approval_agents
from app.config import settings
from app.database import SessionLocal
from app.models import AgentProposal, PurchaseOrder
from tests.conftest import login

BASE = "/api/proposals"
TODAY = date.today().isoformat()


@pytest.fixture(scope="module")
def ap_env(client, admin, setup_data):
    unit = client.post("/api/inventory/units", headers=admin, json={"name": "AP Kilo", "abbreviation": "apk"}).json()
    rice = client.post("/api/inventory/items", headers=admin, json={"name": "AP Rice", "unit_id": unit["id"], "reorder_level": 10}).json()
    salt = client.post("/api/inventory/items", headers=admin, json={"name": "AP Salt", "unit_id": unit["id"], "reorder_level": 5}).json()
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "AP Grains"}).json()
    sup2 = client.post("/api/inventory/suppliers", headers=admin, json={"name": "AP Spices"}).json()
    # 3 kg of rice in store (below its level of 10), bought from AP Grains at 150/kg
    r = client.post("/api/inventory/purchases", headers=admin, json={
        "supplier_id": sup["id"], "purchase_date": TODAY,
        "items": [{"item_id": rice["id"], "quantity": 3, "unit_cost": 150}],
    })
    assert r.status_code == 201, r.text
    users = (("ap_mgr", "manager"), ("ap_store", "storekeeper"), ("ap_cash", "cashier"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username, "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    # a dish with a known cost: Rs 500 price, Rs 250 cost -> 50% food cost
    dish = client.post("/api/menu/items", headers=admin, json={
        "category_id": setup_data["cat"]["id"], "name": "AP Biryani", "price": 500, "cost_price": 250,
    }).json()
    return {"rice": rice, "salt": salt, "sup": sup, "sup2": sup2, "unit": unit, "dish": dish, "cat": setup_data["cat"],
            **{u: login(client, u, "secret123") for u, _ in users}}


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")


def _script(monkeypatch, steps):
    model = ScriptedModel(steps)
    monkeypatch.setattr(approval_agents, "get_model", lambda: model)
    return model


def _outputs(call) -> list[dict]:
    return [json.loads(i["output"]) for i in call.input if isinstance(i, dict) and i.get("type") == "function_call_output"]


def _po_count() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count(PurchaseOrder.id)))


def _store_qty(client, admin, item) -> float:
    return client.get(f"/api/inventory/items/{item['id']}", headers=admin).json()["store_qty"]


def _make(kind, payload, reason="test", agent="Test Agent"):
    """Create a proposal directly through the service, as an agent tool would."""
    from app import proposals

    with SessionLocal() as db:
        p = proposals.create_proposal(db, kind=kind, payload=payload, reason=reason, agent=agent, requested_by_id=None)
        db.commit()
        return p.id


# --------------------------------------------------------------------------- access

def test_roles_and_agent_list(client, admin, ap_env):
    assert client.get(BASE, headers=ap_env["ap_cash"]).status_code == 403
    assert client.get(f"{BASE}/agents", headers=ap_env["ap_cash"]).status_code == 403
    store = client.get(f"{BASE}/agents", headers=ap_env["ap_store"]).json()
    assert [a["key"] for a in store["agents"]] == ["inventory"] and store["configured"] is False
    mgr = client.get(f"{BASE}/agents", headers=ap_env["ap_mgr"]).json()
    assert [a["key"] for a in mgr["agents"]] == ["inventory", "pricing"]
    inv = mgr["agents"][0]
    # the only tool that stores anything is the one that saves a proposal
    assert inv["tools"] == ["get_low_stock", "list_suppliers", "get_purchase_history", "propose_purchase_order"]
    assert client.post(f"{BASE}/agents/pricing/run", headers=ap_env["ap_store"], json={}).status_code == 403
    assert client.post(f"{BASE}/agents/nope/run", headers=ap_env["ap_mgr"], json={}).status_code == 404


def test_run_without_key_is_503(client, ap_env):
    r = client.post(f"{BASE}/agents/inventory/run", headers=ap_env["ap_store"], json={})
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]


# --------------------------------------------------------------------------- inventory agent -> reorder

def test_inventory_agent_proposes_without_ordering(client, admin, ap_env, with_key, monkeypatch):
    env = ap_env
    rice_id, salt_id = env["rice"]["id"], env["salt"]["id"]
    before_pos, before_qty = _po_count(), _store_qty(client, admin, env["rice"])
    line = {"item_id": rice_id, "quantity": 20, "unit_cost": 150}
    model = _script(monkeypatch, [
        [function_call("get_low_stock", {}, call_id="c1")],
        [function_call("propose_purchase_order", {
            "supplier_id": env["sup"]["id"], "lines": [line], "reason": "Rice is at 3 kg against a level of 10.",
        }, call_id="c2")],
        # the same item again, and an inactive-free but unknown item: both refused by the app
        [function_call("propose_purchase_order", {"supplier_id": env["sup"]["id"], "lines": [line], "reason": "again"}, call_id="c3"),
         function_call("propose_purchase_order", {"supplier_id": env["sup2"]["id"], "lines": [{"item_id": 999999, "quantity": 1, "unit_cost": 1}], "reason": "x"}, call_id="c4")],
        [assistant_message("I proposed one purchase order for rice.")],
    ])
    r = client.post(f"{BASE}/agents/inventory/run", headers=env["ap_store"], json={"request": "Check rice"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["summary"] == "I proposed one purchase order for rice."
    assert len(body["proposals"]) == 1
    p = body["proposals"][0]
    assert p["status"] == "pending" and p["kind"] == "reorder" and p["agent"] == "Inventory Agent"
    assert p["title"].startswith("Order 1 item from AP Grains")
    assert p["details"]["lines"][0]["item_name"] == "AP Rice" and p["details"]["lines"][0]["store_qty"] == 3
    assert p["details"]["total"] == 3000
    assert p["requested_by_name"] == "ap_store" and [e["action"] for e in p["events"]] == ["created"]

    # what the model saw: low stock with usage fields, then the app's answers to its proposals
    model.assert_complete()
    low = {row["item_id"]: row for row in _outputs(model.calls[1])[0]}
    assert low[rice_id]["store_qty"] == 3 and low[rice_id]["last_supplier_id"] == env["sup"]["id"]
    assert "avg_daily_usage" in low[rice_id] and low[rice_id]["pending_proposal"] is None
    assert _outputs(model.calls[2])[-1]["ok"] is True
    dup, unknown = _outputs(model.calls[3])[-2:]
    assert "already on pending proposal" in dup["error"] and "not found" in unknown["error"]
    assert "Request from ap_store" in model.calls[0].input[0]["content"]
    assert salt_id not in [ln["item_id"] for ln in p["payload"]["lines"]]

    # nothing was ordered and no stock moved
    assert _po_count() == before_pos
    assert _store_qty(client, admin, env["rice"]) == before_qty


def test_storekeeper_approval_makes_a_draft_po_with_edits(client, admin, ap_env):
    env = ap_env
    pid = next(p["id"] for p in client.get(BASE, headers=env["ap_store"], params={"status": "pending", "kind": "reorder"}).json()
               if p["details"]["supplier_name"] == "AP Grains")
    r = client.post(f"{BASE}/{pid}/approve", headers=env["ap_store"], json={
        "note": "Make it 25", "changes": {"lines": [{"item_id": env["rice"]["id"], "quantity": 25, "unit_cost": 150}]},
    })
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["status"] == "approved" and p["decided_by_name"] == "ap_store" and p["decision_note"] == "Make it 25"
    assert p["result_type"] == "purchase_order" and p["result_no"].startswith("PO-")
    assert [e["action"] for e in p["events"]] == ["created", "edited", "approved"]
    assert "25" in p["events"][1]["detail"]
    po = client.get(f"/api/inventory/purchase-orders/{p['result_id']}", headers=admin).json()
    assert po["status"] == "draft" and po["source"] == "agent" and p["proposal_no"] in po["notes"]
    assert po["items"][0]["quantity"] == 25 and po["total"] == 3750
    # decided once only
    again = client.post(f"{BASE}/{pid}/approve", headers=env["ap_store"], json={})
    assert again.status_code == 400 and "already approved" in again.json()["detail"]
    assert client.post(f"{BASE}/{pid}/reject", headers=env["ap_store"], json={}).status_code == 400


def test_manager_approval_also_approves_the_po(client, admin, ap_env):
    env = ap_env
    pid = _make("reorder", {"supplier_id": env["sup2"]["id"], "lines": [{"item_id": env["salt"]["id"], "quantity": 8, "unit_cost": 40}]})
    p = client.post(f"{BASE}/{pid}/approve", headers=env["ap_mgr"], json={}).json()
    po = client.get(f"/api/inventory/purchase-orders/{p['result_id']}", headers=admin).json()
    assert po["status"] == "approved" and po["approved_by_name"] == "ap_mgr"
    # now on order, so the agent's low-stock view counts it
    low = {row["item_id"]: row for row in approval_agents.low_stock_data()}
    assert low.get(env["salt"]["id"], {}).get("on_order", 8) == 8


def test_failed_approval_changes_nothing_and_is_logged(client, admin, ap_env):
    env = ap_env
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "AP Closing Down"}).json()
    pid = _make("reorder", {"supplier_id": sup["id"], "lines": [{"item_id": env["rice"]["id"], "quantity": 5, "unit_cost": 150}]})
    client.put(f"/api/inventory/suppliers/{sup['id']}", headers=admin, json={"name": "AP Closing Down", "is_active": False})
    before = _po_count()
    r = client.post(f"{BASE}/{pid}/approve", headers=env["ap_mgr"], json={})
    assert r.status_code == 400 and "inactive" in r.json()["detail"]
    assert _po_count() == before
    p = client.get(f"{BASE}/{pid}", headers=env["ap_mgr"]).json()
    assert p["status"] == "pending" and [e["action"] for e in p["events"]] == ["created", "approve_failed"]
    r = client.post(f"{BASE}/{pid}/reject", headers=env["ap_mgr"], json={"note": "Supplier closed"})
    assert r.status_code == 200 and r.json()["status"] == "rejected" and r.json()["events"][-1]["detail"] == "Supplier closed"


def test_reorder_validation(ap_env):
    from app import proposals

    env = ap_env
    bad = [
        ({"supplier_id": 999999, "lines": [{"item_id": env["rice"]["id"], "quantity": 1, "unit_cost": 1}]}, "Supplier"),
        ({"supplier_id": env["sup"]["id"], "lines": []}, "lines"),
        ({"supplier_id": env["sup"]["id"], "lines": [{"item_id": env["rice"]["id"], "quantity": 0, "unit_cost": 1}]}, "quantity"),
        ({"supplier_id": env["sup"]["id"], "lines": [{"item_id": env["rice"]["id"], "quantity": 1, "unit_cost": 1}] * 2}, "only once"),
        ({"supplier_id": env["sup"]["id"], "expected_date": "2020-01-01",
          "lines": [{"item_id": env["rice"]["id"], "quantity": 1, "unit_cost": 1}]}, "past"),
    ]
    for payload, msg in bad:
        with pytest.raises(proposals.ProposalError, match=msg):
            _make("reorder", payload)
    with pytest.raises(proposals.ProposalError, match="reason"):
        _make("reorder", {"supplier_id": env["sup"]["id"], "lines": [{"item_id": env["rice"]["id"], "quantity": 1, "unit_cost": 1}]}, reason=" ")


# --------------------------------------------------------------------------- pricing agent -> price change

def test_pricing_agent_and_manager_approval(client, admin, ap_env, with_key, monkeypatch):
    env = ap_env
    dish_id = env["dish"]["id"]
    model = _script(monkeypatch, [
        [function_call("get_menu_pricing", {"days": 30}, call_id="c1")],
        [function_call("propose_price_change", {"menu_item_id": dish_id, "current_price": 500, "new_price": 800, "reason": "too far"}, call_id="c2"),
         function_call("propose_price_change", {"menu_item_id": dish_id, "current_price": 500, "new_price": 550,
                                                "reason": "Food cost is 50%, well above the 28-35% target."}, call_id="c3")],
        [assistant_message("Proposed a rise for AP Biryani.")],
    ])
    r = client.post(f"{BASE}/agents/pricing/run", headers=env["ap_mgr"], json={})
    assert r.status_code == 200, r.text
    rows = {row["menu_item_id"]: row for row in _outputs(model.calls[1])[0]}
    assert rows[dish_id]["food_cost_pct"] == 50.0 and rows[dish_id]["price"] == 500
    too_far, ok = _outputs(model.calls[2])[-2:]
    assert "at most 25%" in too_far["error"] and ok["ok"] is True
    (p,) = r.json()["proposals"]
    assert p["kind"] == "price_change" and p["details"]["food_cost_pct_now"] == 50 and p["details"]["food_cost_pct_new"] == 45.45
    # the price has not changed yet
    assert client.get("/api/menu/items", headers=admin).json() and _price(client, admin, dish_id) == 500
    # storekeepers can't see or decide price changes
    assert client.get(f"{BASE}/{p['id']}", headers=env["ap_store"]).status_code == 404
    assert client.post(f"{BASE}/{p['id']}/approve", headers=env["ap_store"], json={}).status_code == 404

    r = client.post(f"{BASE}/{p['id']}/approve", headers=env["ap_mgr"], json={"changes": {"new_price": 560}})
    assert r.status_code == 200, r.text
    assert r.json()["result_type"] == "menu_item" and r.json()["payload"]["new_price"] == 560
    assert _price(client, admin, dish_id) == 560


def test_price_changed_meanwhile_is_refused(client, admin, ap_env):
    env = ap_env
    dish_id = env["dish"]["id"]
    current = _price(client, admin, dish_id)
    pid = _make("price_change", {"menu_item_id": dish_id, "old_price": current, "new_price": current + 40})
    client.put(f"/api/menu/items/{dish_id}", headers=admin, json={
        "category_id": env["cat"]["id"], "name": "AP Biryani", "price": current + 10, "cost_price": 250,
    })
    r = client.post(f"{BASE}/{pid}/approve", headers=env["ap_mgr"], json={})
    assert r.status_code == 409 and "after this was proposed" in r.json()["detail"]
    assert _price(client, admin, dish_id) == current + 10
    detail = client.get(f"{BASE}/{pid}", headers=env["ap_mgr"]).json()
    assert detail["status"] == "pending" and detail["details"]["price_changed_since"] is True


def test_summary_counts_pending(client, ap_env):
    s = client.get(f"{BASE}/summary", headers=ap_env["ap_mgr"]).json()
    assert s["by_kind"]["price_change"] >= 1 and s["pending"] == sum(s["by_kind"].values())
    store = client.get(f"{BASE}/summary", headers=ap_env["ap_store"]).json()
    assert list(store["by_kind"]) == ["reorder"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AgentProposal.id)).where(AgentProposal.status == "pending")) >= 1


def _price(client, admin, item_id) -> float:
    return next(i["price"] for i in client.get("/api/menu/items", headers=admin).json() if i["id"] == item_id)
