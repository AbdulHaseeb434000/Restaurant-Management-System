"""Editable roles & permissions, and the audit log."""

import importlib.util
from pathlib import Path

import pytest

from app import analyst, proposals
from app.database import SessionLocal
from app.models import User
from app.permissions import ADMIN_ONLY, ALL_KEYS, DEFAULT_GRANTS
from tests.conftest import login

PW = "secret123"


@pytest.fixture(scope="module")
def env(client, admin, setup_data):
    users = (("rb_mgr", "manager"), ("rb_cash", "cashier"), ("rb_wait", "waiter"), ("rb_kit", "kitchen"),
             ("rb_store", "storekeeper"))
    ids = {}
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username.upper(),
                                                           "password": PW, "role": role})
        assert r.status_code == 201, r.text
        ids[username] = r.json()["id"]
    return {"d": setup_data, "ids": ids, **{u: login(client, u, PW) for u, _ in users}}


def _completed_order(client, headers, d):
    r = client.post("/api/orders", headers=headers, json={
        "order_type": "takeaway", "items": [{"menu_item_id": d["fries"]["id"], "quantity": 1}],
    })
    assert r.status_code == 201, r.text
    order = r.json()
    r = client.post(f"/api/orders/{order['id']}/payments", headers=headers,
                    json={"method": "card", "amount": order["total"]})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/orders/{order['id']}/complete", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _audit(client, headers, **params):
    r = client.get("/api/audit", headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------------------------- defaults keep old behaviour

def test_migration_seeds_the_same_defaults_as_the_code():
    # 0007 seeds the first defaults; later migrations add grants for permissions they introduce
    from_migration: dict[str, set[str]] = {}
    versions = Path(__file__).resolve().parent.parent / "migrations" / "versions"
    for name in ("0007_audit_log_and_roles.py", "0009_reservations.py", "0010_device_manager.py",
                 "0012_ai_insights.py", "0014_loss_prevention_alerts.py",
                 "0015_online_ordering.py"):
        spec = importlib.util.spec_from_file_location(name[:-3], versions / name)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for perm, roles in mod.GRANTS.items():
            for r in roles:
                from_migration.setdefault(r, set()).add(perm)
    assert from_migration == DEFAULT_GRANTS
    assert not any(ADMIN_ONLY & perms for perms in DEFAULT_GRANTS.values())


def test_me_lists_permissions(client, admin, env):
    me = client.get("/api/auth/me", headers=admin).json()
    assert set(me["permissions"]) == ALL_KEYS and me["role_name"] == "Admin"
    me = client.get("/api/auth/me", headers=env["rb_cash"]).json()
    assert set(me["permissions"]) == DEFAULT_GRANTS["cashier"] and me["role_name"] == "Cashier"
    login_user = client.post("/api/auth/login", data={"username": "rb_wait", "password": PW}).json()["user"]
    assert set(login_user["permissions"]) == DEFAULT_GRANTS["waiter"]


@pytest.mark.parametrize("who,method,url,allowed", [
    ("rb_wait", "post", "/api/menu/categories", False),
    ("rb_mgr", "post", "/api/menu/categories", True),
    ("rb_cash", "get", "/api/dashboard", True),
    ("rb_wait", "get", "/api/dashboard", False),
    ("rb_kit", "get", "/api/kitchen/tickets", True),
    ("rb_store", "get", "/api/kitchen/tickets", False),
    ("rb_kit", "get", "/api/inventory/purchase-orders", True),
    ("rb_cash", "get", "/api/inventory/purchase-orders", False),
    ("rb_store", "get", "/api/inventory/suppliers", True),
    ("rb_wait", "get", "/api/inventory/suppliers", False),
    ("rb_cash", "get", "/api/expenses/categories", True),
    ("rb_cash", "get", "/api/expenses", False),
    ("rb_store", "get", "/api/proposals/summary", True),
    ("rb_cash", "get", "/api/proposals/summary", False),
    ("rb_mgr", "get", "/api/users", False),
    ("rb_mgr", "get", "/api/roles", False),
    ("rb_mgr", "get", "/api/audit", True),
    ("rb_cash", "get", "/api/audit", False),
])
def test_default_roles_keep_their_old_access(client, env, who, method, url, allowed):
    r = getattr(client, method)(url, headers=env[who], **({"json": {"name": f"rb-{who}"}} if method == "post" else {}))
    assert r.status_code != 404, r.text  # a wrong URL would pass silently otherwise
    assert (r.status_code != 403) == allowed, (r.status_code, r.text)


def test_report_list_follows_permissions(client, env):
    cash = {r["key"] for r in client.get("/api/reports", headers=env["rb_cash"]).json()}
    assert cash == {"day-end"}
    assert len(client.get("/api/reports", headers=env["rb_mgr"]).json()) > 10


# --------------------------------------------------------------------------- roles API

def test_roles_list_and_guards(client, admin, env):
    roles = client.get("/api/roles", headers=admin).json()
    keys = [r["key"] for r in roles]
    assert keys[:6] == ["admin", "manager", "cashier", "waiter", "kitchen", "storekeeper"]
    adm = roles[0]
    assert adm["locked"] and set(adm["permissions"]) == ALL_KEYS
    assert len(client.get("/api/permissions", headers=admin).json()) == len(ALL_KEYS)

    r = client.put("/api/roles/admin", headers=admin, json={"permissions": []})
    assert r.status_code == 400
    r = client.put("/api/roles/manager", headers=admin, json={"permissions": ["users.manage"]})
    assert r.status_code == 400 and "admin" in r.json()["detail"]
    r = client.put("/api/roles/manager", headers=admin, json={"permissions": ["no.such"]})
    assert r.status_code == 400
    assert client.delete("/api/roles/cashier", headers=admin).status_code == 400
    # a manager cannot touch roles at all
    assert client.put("/api/roles/manager", headers=env["rb_mgr"], json={"permissions": []}).status_code == 403
    assert client.post("/api/roles", headers=env["rb_mgr"], json={"key": "x1", "name": "X"}).status_code == 403


def test_custom_role_end_to_end(client, admin, env):
    d = env["d"]
    r = client.post("/api/roles", headers=admin, json={
        "key": "supervisor", "name": "Shift supervisor", "copy_from": "cashier", "permissions": ["orders.reopen"],
    })
    assert r.status_code == 201, r.text
    role = r.json()
    assert set(role["permissions"]) == DEFAULT_GRANTS["cashier"] | {"orders.reopen"} and not role["is_system"]
    assert client.post("/api/roles", headers=admin, json={"key": "supervisor", "name": "Dup"}).status_code == 409
    assert client.post("/api/roles", headers=admin, json={"key": "Bad Key", "name": "x"}).status_code == 422

    # users can only get roles that exist
    r = client.post("/api/users", headers=admin, json={"username": "rb_ghost", "full_name": "G", "password": PW, "role": "ghost"})
    assert r.status_code == 400
    r = client.post("/api/users", headers=admin, json={"username": "rb_sup", "full_name": "Sup", "password": PW, "role": "supervisor"})
    assert r.status_code == 201, r.text
    sup_id = r.json()["id"]
    sup = login(client, "rb_sup", PW)
    me = client.get("/api/auth/me", headers=sup).json()
    assert me["role"] == "supervisor" and me["role_name"] == "Shift supervisor" and "orders.reopen" in me["permissions"]

    order = _completed_order(client, sup, d)  # cashier abilities copied over
    assert client.post(f"/api/orders/{order['id']}/reopen", headers=sup).status_code == 200
    assert client.post(f"/api/orders/{order['id']}/reopen", headers=env["rb_cash"]).status_code == 403

    # take the permission away: the very next request is refused (no new login needed)
    perms = [p for p in role["permissions"] if p != "orders.reopen"]
    r = client.put("/api/roles/supervisor", headers=admin, json={"permissions": perms, "name": "Supervisor"})
    assert r.status_code == 200 and r.json()["name"] == "Supervisor"
    client.post(f"/api/orders/{order['id']}/complete", headers=sup)
    assert client.post(f"/api/orders/{order['id']}/reopen", headers=sup).status_code == 403

    # a built-in role can be changed too, and the change applies at once
    waiter_perms = sorted(DEFAULT_GRANTS["waiter"] | {"orders.discount"})
    assert client.put("/api/roles/waiter", headers=admin, json={"permissions": waiter_perms}).status_code == 200
    me = client.get("/api/auth/me", headers=env["rb_wait"]).json()
    assert "orders.discount" in me["permissions"]
    client.put("/api/roles/waiter", headers=admin, json={"permissions": sorted(DEFAULT_GRANTS["waiter"])})

    # delete: refused while a user has it
    assert client.delete("/api/roles/supervisor", headers=admin).status_code == 400
    assert client.put(f"/api/users/{sup_id}", headers=admin, json={"role": "cashier"}).status_code == 200
    assert client.delete("/api/roles/supervisor", headers=admin).status_code == 204
    assert "supervisor" not in [r["key"] for r in client.get("/api/roles", headers=admin).json()]


def test_agents_follow_role_permissions(client, admin, env):
    """The AI tools check permissions, not role names, so an edited role changes what agents may do."""
    client.post("/api/roles", headers=admin, json={"key": "buyer", "name": "Buyer", "permissions": ["ai.reorder", "analyst.use"]})
    with SessionLocal() as db:
        u = User(username="rb_buyer", full_name="Buyer", role="buyer", password_hash="x")
        db.add(u)
        db.flush()
        assert proposals.kinds_for(u) == ["reorder"]
        assert analyst.analyst_allowed(u)
        ctx = analyst.AnalystContext(user_id=u.id, role=u.role, perms=frozenset({"ai.reorder", "analyst.use"}))
        assert analyst.list_reports_data(ctx) == []  # the analyst reads only reports the role may run
        ctx = analyst.AnalystContext(user_id=u.id, role=u.role, perms=frozenset({"reports.day_end"}))
        assert [r["key"] for r in analyst.list_reports_data(ctx)] == ["day-end"]
        db.rollback()
    client.delete("/api/roles/buyer", headers=admin)


# --------------------------------------------------------------------------- audit log

def test_audit_records_sensitive_actions(client, admin, env):
    d, mgr = env["d"], env["rb_mgr"]

    # menu price change (and a save without a price change records nothing)
    item = client.get("/api/menu/items", headers=admin).json()
    burger = next(i for i in item if i["id"] == d["burger"]["id"])
    body = {k: burger[k] for k in ("category_id", "name", "code", "description", "price", "cost_price")
            if k in burger}
    body["price"] = 550
    r = client.put(f"/api/menu/items/{burger['id']}", headers=mgr, json={**burger, **body})
    assert r.status_code == 200, r.text
    rows = _audit(client, mgr, action="menu.price_change")["items"]
    assert rows[0]["user_name"] == "RB_MGR" and rows[0]["before"]["price"] == 500 and rows[0]["after"]["price"] == 550
    n = _audit(client, mgr, action="menu.price_change")["total"]
    client.put(f"/api/menu/items/{burger['id']}", headers=mgr, json={**burger, **body})
    assert _audit(client, mgr, action="menu.price_change")["total"] == n
    body["price"] = 500
    client.put(f"/api/menu/items/{burger['id']}", headers=mgr, json={**burger, **body})

    # order: discount, void, cancel
    order = client.post("/api/orders", headers=env["rb_cash"], json={
        "order_type": "takeaway", "send_to_kitchen": True,
        "items": [{"menu_item_id": d["burger"]["id"], "quantity": 2}],
    }).json()
    oid = order["id"]
    assert client.post(f"/api/orders/{oid}/discount", headers=env["rb_cash"],
                       json={"discount_type": "percent", "discount_value": 10}).status_code == 200
    line = order["items"][0]["id"]
    assert client.post(f"/api/orders/{oid}/items/{line}/void", headers=env["rb_cash"],
                       json={"reason": "Customer changed mind", "quantity": 1}).status_code == 200
    assert client.post(f"/api/orders/{oid}/cancel", headers=env["rb_cash"], json={"reason": "Left"}).status_code == 200
    rows = _audit(client, mgr, action="order", q=order["order_no"])["items"]
    assert [r["action"] for r in rows] == ["order.cancel", "order.item_void", "order.discount"]
    assert all(r["user_role"] == "cashier" and r["entity_id"] == str(oid) for r in rows)
    assert "Customer changed mind" in rows[1]["summary"]

    # user change, role change, settings change
    client.put(f"/api/users/{env['ids']['rb_kit']}", headers=admin, json={"hourly_rate": 300, "password": "newpass123"})
    row = _audit(client, admin, action="user.update")["items"][0]
    assert row["after"]["hourly_rate"] == 300 and row["after"]["password"] == "reset"
    assert "newpass123" not in str(row)
    rows = _audit(client, admin, entity_type="role")["items"]
    assert {"role.create", "role.update", "role.delete"} <= {r["action"] for r in rows}

    # filters
    page = _audit(client, admin, limit=2)
    assert len(page["items"]) == 2 and page["total"] > 2
    assert _audit(client, admin, user_id=env["ids"]["rb_cash"], action="order.cancel")["total"] >= 1
    assert _audit(client, admin, date_from="2000-01-01", date_to="2000-01-02")["total"] == 0
    labels = {a["key"]: a["label"] for a in client.get("/api/audit/actions", headers=mgr).json()}
    assert labels["order.cancel"] == "Order cancelled"


def test_audit_stock_adjustment_and_purchase_order(client, admin, env):
    store = env["rb_store"]
    units = client.get("/api/inventory/units", headers=admin).json()
    item = client.post("/api/inventory/items", headers=store, json={
        "name": "RB Flour", "unit_id": units[0]["id"], "reorder_level": 5,
    })
    assert item.status_code == 201, item.text
    item = item.json()
    r = client.post("/api/inventory/adjustments", headers=store, json={
        "item_id": item["id"], "location": "store", "reason": "count_correction", "quantity": 10, "unit_cost": 50,
        "adjustment_date": "2026-12-17",
    })
    assert r.status_code == 201, r.text
    row = _audit(client, admin, action="stock.adjustment")["items"][0]
    assert "RB Flour" in row["summary"] and row["after"]["quantity"] == 10
    # kitchen staff still limited to kitchen stock
    r = client.post("/api/inventory/adjustments", headers=env["rb_kit"], json={
        "item_id": item["id"], "location": "store", "reason": "wastage", "quantity": -1, "adjustment_date": "2026-12-17",
    })
    assert r.status_code == 403

    sup = client.post("/api/inventory/suppliers", headers=store, json={"name": "RB Mills"}).json()
    po = client.post("/api/inventory/purchase-orders", headers=store, json={
        "supplier_id": sup["id"], "order_date": "2026-12-17",
        "items": [{"item_id": item["id"], "quantity": 5, "unit_cost": 50}],
    })
    assert po.status_code == 201, po.text
    po = po.json()
    assert client.post(f"/api/inventory/purchase-orders/{po['id']}/approve", headers=store).status_code == 403
    assert client.post(f"/api/inventory/purchase-orders/{po['id']}/approve", headers=env["rb_mgr"]).status_code == 200
    row = _audit(client, admin, action="purchase_order.approve")["items"][0]
    assert row["summary"].startswith(f"Approved {po['po_no']}") and row["user_name"] == "RB_MGR"


def test_audit_log_is_read_only(client, admin):
    assert client.delete("/api/audit", headers=admin).status_code == 405
    assert client.post("/api/audit", headers=admin, json={}).status_code == 405


def test_audit_ai_proposal_decisions(client, admin, env):
    d, mgr = env["d"], env["rb_mgr"]
    fries = next(i for i in client.get("/api/menu/items", headers=admin).json() if i["id"] == d["fries"]["id"])
    with SessionLocal() as db:
        ids = []
        for new in (210, 220):
            p = proposals.create_proposal(db, kind="price_change", agent="Pricing Agent", requested_by_id=None,
                                          reason="test", payload={"menu_item_id": fries["id"], "old_price": fries["price"],
                                                                  "new_price": new})
            db.commit()
            ids.append(p.id)
            if new == 210:
                assert client.post(f"/api/proposals/{p.id}/approve", headers=mgr, json={}).status_code == 200
                fries["price"] = 210
    # the second was made against the old price; reject it
    assert client.post(f"/api/proposals/{ids[1]}/reject", headers=mgr, json={"note": "no"}).status_code == 200

    rows = _audit(client, admin, source="agent")["items"]
    acts = [r["action"] for r in rows[:3]]
    assert acts == ["proposal.reject", "proposal.approve", "menu.price_change"]
    assert all(r["agent"] == "Pricing Agent" and r["user_name"] == "RB_MGR" for r in rows[:3])
    assert rows[2]["after"]["price"] == 210 and rows[2]["before"]["price"] == 200
    # a storekeeper may not decide price changes (default roles)
    assert client.post(f"/api/proposals/{ids[1]}/approve", headers=env["rb_store"], json={}).status_code in (403, 404)
