"""Menu engineering: the classification maths, the screen's API and the agent (scripted model, no key needed).

Sales are moved back to March 2020 so they don't mix with orders other tests create today."""

import json
from datetime import date, datetime

import pytest
from agents.testing import ScriptedModel, function_call
from sqlalchemy import func, select, text

from app import menu_engineering as me
from app.config import settings
from app.database import SessionLocal
from app.models import AgentProposal, AuditLog
from app.utils import TZ
from tests.conftest import login

BASE = "/api/menu-engineering"
DAY = date(2020, 3, 10)
PERIOD = {"date_from": "2020-03-01", "date_to": "2020-03-31"}


# --------------------------------------------------------------------------- the maths (no database)

def _dish(i, price, cost, qty, revenue=None):
    return {"menu_item_id": i, "item": f"Dish {i}", "category": "Mains", "price": price, "cost": cost, "qty": qty,
            "revenue": price * qty if revenue is None else revenue}


def test_classify_four_quadrants():
    res = me.classify([
        _dish(1, 1000, 300, 40),  # margin 700, mix 44.44% -> star
        _dish(2, 500, 300, 40),   # margin 200, mix 44.44% -> plowhorse
        _dish(3, 1200, 400, 5),   # margin 800, mix 5.56%  -> puzzle
        _dish(4, 400, 300, 5),    # margin 100, mix 5.56%  -> dog
        _dish(5, 600, 0, 10),     # no recipe cost -> not placed, not counted
    ])
    assert res["dishes_analysed"] == 4 and res["portions_sold"] == 90
    assert res["popularity_threshold_pct"] == 17.5  # 70% x 100 / 4
    assert res["total_contribution"] == 40500 and res["average_contribution_margin"] == 450
    by_id = {r["menu_item_id"]: r for r in res["items"]}
    assert {i: by_id[i]["class"] for i in by_id} == {1: "star", 2: "plowhorse", 3: "puzzle", 4: "dog"}
    assert by_id[1]["menu_mix_pct"] == 44.44 and by_id[3]["menu_mix_pct"] == 5.56
    assert by_id[2]["contribution_margin"] == 200 and by_id[2]["total_contribution"] == 8000
    assert by_id[2]["food_cost_pct"] == 60.0 and by_id[2]["class_label"] == "Steady seller"
    assert res["counts"] == {"star": 1, "plowhorse": 1, "puzzle": 1, "dog": 1}
    assert [r["class"] for r in res["items"]] == ["star", "plowhorse", "puzzle", "dog"]
    (un,) = res["unclassified"]
    assert un["menu_item_id"] == 5 and "recipe" in un["why"]


def test_classify_edges():
    # exactly on both thresholds counts as popular and profitable (>=)
    res = me.classify([_dish(1, 100, 50, 7), _dish(2, 100, 50, 13)])  # threshold 35%; mix 35% and 65%
    assert {r["menu_item_id"]: r["class"] for r in res["items"]} == {1: "star", 2: "star"}
    # a dish that sold nothing in a busy period is less popular; its margin decides puzzle vs dog
    res = me.classify([_dish(1, 300, 100, 10), _dish(2, 900, 100, 0), _dish(3, 150, 100, 0)])
    by = {r["menu_item_id"]: r["class"] for r in res["items"]}
    assert by[2] == "puzzle" and by[3] == "dog"
    # no sales at all: nothing can be placed
    res = me.classify([_dish(1, 300, 100, 0), _dish(2, 200, 50, 0)])
    assert all(r["class"] is None for r in res["items"]) and res["average_contribution_margin"] is None
    assert res["counts"] == {"star": 0, "plowhorse": 0, "puzzle": 0, "dog": 0}
    # nothing costed
    res = me.classify([_dish(1, 300, 0, 4)])
    assert res["dishes_analysed"] == 0 and res["popularity_threshold_pct"] == 0 and len(res["unclassified"]) == 1


def test_period_rules():
    assert me.parse_period(date(2020, 3, 1), date(2020, 3, 31)) == (date(2020, 3, 1), date(2020, 3, 31))
    with pytest.raises(me.MenuEngineeringError):
        me.parse_period(date(2020, 3, 2), date(2020, 3, 1))
    with pytest.raises(me.MenuEngineeringError):
        me.parse_period(date(2019, 1, 1), date(2020, 3, 1))


# --------------------------------------------------------------------------- API with real orders

def _order(client, headers, item_id, qty):
    r = client.post("/api/orders", headers=headers, json={"order_type": "takeaway",
                                                          "items": [{"menu_item_id": item_id, "quantity": qty}]})
    assert r.status_code == 201, r.text
    order = r.json()
    r = client.post(f"/api/orders/{order['id']}/complete", headers=headers,
                    json={"payments": [{"method": "cash", "amount": order["total"]}]})
    assert r.status_code == 200, r.text
    return r.json()["id"]


@pytest.fixture(scope="module")
def me_env(client, admin):
    cat = client.post("/api/menu/categories", headers=admin, json={"name": "ME Mains"}).json()

    def dish(name, price, cost):
        r = client.post("/api/menu/items", headers=admin, json={"category_id": cat["id"], "name": name,
                                                                 "price": price, "cost_price": cost})
        assert r.status_code == 201, r.text
        return r.json()

    d = {"star": dish("ME Karahi", 1000, 300), "plow": dish("ME Daal", 500, 300),
         "puzzle": dish("ME Lobster", 1200, 400), "dog": dish("ME Salad", 400, 300), "nocost": dish("ME Special", 600, 0)}
    ids = [_order(client, admin, d["star"]["id"], 40), _order(client, admin, d["plow"]["id"], 40),
           _order(client, admin, d["puzzle"]["id"], 5), _order(client, admin, d["dog"]["id"], 5),
           _order(client, admin, d["nocost"]["id"], 10)]
    at = datetime(DAY.year, DAY.month, DAY.day, 13, tzinfo=TZ)
    with SessionLocal() as db:
        db.execute(text("UPDATE orders SET created_at = :at, completed_at = :at WHERE id = ANY(:ids)"), {"at": at, "ids": ids})
        db.commit()
    users = (("me_mgr", "manager"), ("me_store", "storekeeper"), ("me_cash", "cashier"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": f"{username} name",
                                                            "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    return {"cat": cat, **d, **{u: login(client, u, "secret123") for u, _ in users}}


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")


def _script(monkeypatch, steps):
    model = ScriptedModel(steps)
    monkeypatch.setattr(me, "get_model", lambda: model)
    return model


def _outputs(call) -> list[dict]:
    return [json.loads(i["output"]) for i in call.input if isinstance(i, dict) and i.get("type") == "function_call_output"]


def _price(client, admin, item_id) -> float:
    return next(i for i in client.get("/api/menu/items", headers=admin).json() if i["id"] == item_id)["price"]


def test_analysis_endpoint(client, me_env):
    r = client.get(BASE, headers=me_env["me_mgr"], params={**PERIOD, "category_id": me_env["cat"]["id"]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["category_name"] == "ME Mains" and data["days"] == 31 and data["portions_sold"] == 90
    by = {row["item"]: row for row in data["items"]}
    assert by["ME Karahi"]["class"] == "star" and by["ME Daal"]["class"] == "plowhorse"
    assert by["ME Lobster"]["class"] == "puzzle" and by["ME Salad"]["class"] == "dog"
    assert by["ME Daal"]["revenue"] == 20000 and by["ME Daal"]["qty_sold"] == 40
    assert [u["item"] for u in data["unclassified"]] == ["ME Special"]
    assert data["agent"] == {"configured": False, "can_run": True}
    # a period with nothing sold: everything shown, nothing placed
    r = client.get(BASE, headers=me_env["me_mgr"], params={"date_from": "2019-01-01", "date_to": "2019-01-31",
                                                           "category_id": me_env["cat"]["id"]})
    assert r.json()["portions_sold"] == 0 and all(row["class"] is None for row in r.json()["items"])
    # bad input
    assert client.get(BASE, headers=me_env["me_mgr"], params={"date_from": "2020-03-05", "date_to": "2020-03-01"}).status_code == 400
    assert client.get(BASE, headers=me_env["me_mgr"], params={"category_id": 999999}).status_code == 400


def test_access(client, me_env):
    assert client.get(BASE, headers=me_env["me_cash"]).status_code == 403
    assert client.get(BASE, headers=me_env["me_store"]).status_code == 403
    assert client.post(f"{BASE}/run", headers=me_env["me_store"], json=PERIOD).status_code == 403
    assert client.get(f"{BASE}/latest", headers=me_env["me_cash"]).status_code == 403


def test_run_without_key_is_503(client, me_env):
    r = client.post(f"{BASE}/run", headers=me_env["me_mgr"], json=PERIOD)
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]


def test_agent_proposes_and_publishes(client, admin, me_env, with_key, monkeypatch):
    plow, star, dog, puzzle = (me_env[k]["id"] for k in ("plow", "star", "dog", "puzzle"))
    good_recs = [
        {"menu_item_id": plow, "action": "raise_price",
         "note": "Sells 40 portions but earns 200 a plate against an average of 450. Proposed 550."},
        {"menu_item_id": dog, "action": "consider_dropping", "note": "Only 5 sold, margin 100 and 75.0% food cost."},
        {"menu_item_id": star, "action": "feature", "note": "Best earner: 28000 of margin from 40 portions."},
    ]
    model = _script(monkeypatch, [
        [function_call("get_menu_engineering", {}, call_id="c1")],
        [function_call("propose_price_change", {"menu_item_id": puzzle, "current_price": 1200, "new_price": 1800,
                                                "reason": "too far"}, call_id="c2"),
         function_call("propose_price_change", {"menu_item_id": plow, "current_price": 500, "new_price": 550,
                                                "reason": "Steady seller with a 200 margin against 450 average."}, call_id="c3"),
         function_call("propose_price_change", {"menu_item_id": me_env["nocost"]["id"], "current_price": 600,
                                                "new_price": 650, "reason": "x"}, call_id="c4")],
        [function_call("publish_write_up", {"summary": "Daal earns 3333 less than it should.",
                                            "recommendations": good_recs}, call_id="c5")],
        [function_call("publish_write_up", {"summary": "4 dishes placed: one of each class. Daal needs a price rise.",
                                            "recommendations": good_recs + [{"menu_item_id": 424242, "action": "keep", "note": "?"}]},
                       call_id="c6")],
        [function_call("publish_write_up", {"summary": "4 dishes placed: one of each class. Daal needs a price rise.",
                                            "recommendations": good_recs}, call_id="c7")],
    ])
    before = {k: _price(client, admin, me_env[k]["id"]) for k in ("plow", "puzzle")}
    r = client.post(f"{BASE}/run", headers=me_env["me_mgr"], json={**PERIOD, "category_id": me_env["cat"]["id"]})
    assert r.status_code == 200, r.text

    (analysis,) = _outputs(model.calls[1])
    assert {row["item"]: row["class"] for row in analysis["items"]}["ME Daal"] == "plowhorse"
    too_far, ok, nocost = _outputs(model.calls[2])[-3:]
    assert "at most 25%" in too_far["error"] and ok["ok"] is True and "not one of the analysed" in nocost["error"]
    assert ok["new_contribution_margin"] == 250 and ok["new_food_cost_pct"] == 54.5
    assert "3333" in _outputs(model.calls[3])[-1]["error"]
    assert "not in the analysis" in _outputs(model.calls[4])[-1]["error"]

    body = r.json()
    run = body["run"]
    assert run["status"] == "ok" and run["summary"].startswith("4 dishes placed")
    assert [rec["item"] for rec in run["recommendations"]] == ["ME Daal", "ME Salad", "ME Karahi"]
    assert run["recommendations"][0]["proposal_no"] == ok["proposal_no"] and run["recommendations"][0]["class"] == "plowhorse"
    assert run["recommendations"][1]["action_label"] == "Consider dropping"
    (p,) = body["proposals"]
    assert p["kind"] == "price_change" and p["status"] == "pending" and p["agent"] == "Menu Engineering Agent"
    assert p["details"]["new_price"] == 550
    # nothing changed: prices stay until a manager approves on AI Approvals
    assert {k: _price(client, admin, me_env[k]["id"]) for k in ("plow", "puzzle")} == before
    # the run is audit-logged and the latest write-up can be read back
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.action == "ai.menu_engineering").order_by(AuditLog.id.desc())).first()
        assert row.source == "agent" and row.agent == "Menu Engineering Agent" and row.user_name == "me_mgr name"
    latest = client.get(f"{BASE}/latest", headers=me_env["me_mgr"]).json()["run"]
    assert latest["id"] == run["id"] and latest["category_name"] == "ME Mains" and latest["proposals"][0]["proposal_no"] == ok["proposal_no"]
    # the analysis now shows the pending proposal, and the agent won't propose that dish again
    data = client.get(BASE, headers=me_env["me_mgr"], params={**PERIOD, "category_id": me_env["cat"]["id"]}).json()
    assert {row["item"]: row["pending_proposal"] for row in data["items"]}["ME Daal"] == ok["proposal_no"]
    # the manager approves it the normal way
    r = client.post(f"/api/proposals/{p['id']}/approve", headers=me_env["me_mgr"], json={})
    assert r.status_code == 200, r.text
    assert _price(client, admin, plow) == 550


def test_third_publish_keeps_only_checked_recommendations(client, me_env, with_key, monkeypatch):
    bad = {"menu_item_id": me_env["dog"]["id"], "action": "rework_recipe", "note": "Margin is 12345."}
    good = {"menu_item_id": me_env["puzzle"]["id"], "action": "promote", "note": "Margin 800 but only 5 sold."}
    publish = lambda cid: [function_call("publish_write_up", {"summary": "Menu check.", "recommendations": [bad, good]}, call_id=cid)]  # noqa: E731
    _script(monkeypatch, [[function_call("get_menu_engineering", {}, call_id="a")], publish("b"), publish("c"), publish("d")])
    r = client.post(f"{BASE}/run", headers=me_env["me_mgr"], json={**PERIOD, "category_id": me_env["cat"]["id"]})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert [rec["item"] for rec in run["recommendations"]] == ["ME Lobster"] and run["dropped"] == 1
    assert r.json()["proposals"] == []


def test_agent_that_never_publishes_is_a_readable_error(client, me_env, with_key, monkeypatch):
    from agents.testing import assistant_message

    _script(monkeypatch, [[function_call("get_menu_engineering", {}, call_id="a")], [assistant_message("All good.")]])
    with SessionLocal() as db:
        before = db.scalar(select(func.count(AgentProposal.id)))
    r = client.post(f"{BASE}/run", headers=me_env["me_mgr"], json=PERIOD)
    assert r.status_code == 502 and "without a write-up" in r.json()["detail"]
    latest = client.get(f"{BASE}/latest", headers=me_env["me_mgr"]).json()["run"]
    assert latest["status"] == "error" and "without a write-up" in latest["error"]
    with SessionLocal() as db:
        assert db.scalar(select(func.count(AgentProposal.id))) == before
