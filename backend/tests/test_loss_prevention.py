"""Loss Prevention scan, Operations Monitor (kitchen delays, staffing) and the Alerts API.

Detection is checked without any AI. The Loss Prevention Agent is checked with a scripted model, so no API
key is needed. Loss data is placed on a fixed day in 2020 so it doesn't mix with what other tests create
today; kitchen tickets are live, so those tests move a ticket's sent time back instead.
"""

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import openai
import pytest
from agents.testing import ModelStep, ScriptedModel, function_call
from sqlalchemy import delete, select, text

from app import insights, loss_prevention as lp, ops_monitor, staff_rules
from app.alert_models import Alert, LossScan
from app.config import settings
from app.database import SessionLocal
from app.models import AuditLog, CashShift, InventoryItem, RecipeLine, RosterShift, StockAdjustment, StockMovement
from app.utils import TZ
from tests.conftest import login

DAY = date(2020, 6, 16)  # a Tuesday
BASE = "/api/alerts"


def _order(client, headers, item_id, qty, discount=None, void=False, complete=True):
    r = client.post("/api/orders", headers=headers, json={"order_type": "takeaway",
                                                          "items": [{"menu_item_id": item_id, "quantity": qty}]})
    assert r.status_code == 201, r.text
    order = r.json()
    if void:
        order = client.post(f"/api/orders/{order['id']}/send-to-kitchen", headers=headers).json()
        line = order["items"][0]
        r = client.post(f"/api/orders/{order['id']}/items/{line['id']}/void", headers=headers,
                        json={"reason": "Wrong item", "quantity": 1})
        assert r.status_code == 200, r.text
        order = r.json()
    if discount:
        r = client.post(f"/api/orders/{order['id']}/discount", headers=headers,
                        json={"discount_type": "amount", "discount_value": discount})
        assert r.status_code == 200, r.text
        order = r.json()
    if complete:
        r = client.post(f"/api/orders/{order['id']}/complete", headers=headers,
                        json={"payments": [{"method": "cash", "amount": order["total"]}]})
        assert r.status_code == 200, r.text
        order = r.json()
    return order


def _move(order_ids, day: date, hour: int = 13, minute: int = 0):
    at = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
    with SessionLocal() as db:
        db.execute(text("UPDATE orders SET created_at = :at, completed_at = :at WHERE id = ANY(:ids)"),
                   {"at": at, "ids": list(order_ids)})
        db.execute(text("UPDATE order_items SET created_at = :at WHERE order_id = ANY(:ids)"),
                   {"at": at, "ids": list(order_ids)})
        db.commit()


@pytest.fixture(scope="module")
def lp_env(client, admin, setup_data):
    users = (("lp_mgr", "manager"), ("lp_cash", "cashier"), ("lp_cook", "kitchen"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": f"{username} name",
                                                            "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    hdr = {u: login(client, u, "secret123") for u, _ in users}
    ids = {u["username"]: u["id"] for u in client.get("/api/users", headers=admin).json()}
    burger = setup_data["burger"]["id"]
    # the scanned day: the cashier gives 2 discounts and voids 2 items (none in the 28 days before)
    day_orders = [_order(client, hdr["lp_cash"], burger, 1, discount=60),
                  _order(client, hdr["lp_cash"], burger, 1, discount=40),
                  _order(client, hdr["lp_cash"], burger, 2, void=True),
                  _order(client, hdr["lp_cash"], burger, 2, void=True)]
    _move([o["id"] for o in day_orders], DAY)
    # the manager removes 2 payments on that day (refunds / corrections)
    for _ in range(2):
        o = _order(client, hdr["lp_mgr"], burger, 1, complete=False)
        o = client.post(f"/api/orders/{o['id']}/payments", headers=hdr["lp_mgr"], json={"method": "cash", "amount": 200}).json()
        pay = o["payments"][0]["id"]
        assert client.delete(f"/api/orders/{o['id']}/payments/{pay}", headers=hdr["lp_mgr"]).status_code == 200
        assert client.post(f"/api/orders/{o['id']}/cancel", headers=hdr["lp_mgr"], json={"reason": "test"}).status_code == 200
    at = datetime(DAY.year, DAY.month, DAY.day, 15, 0, tzinfo=TZ)
    with SessionLocal() as db:
        db.execute(text("UPDATE audit_log SET created_at = :at WHERE action = 'order.payment_delete' "
                        "AND user_name = 'lp_mgr name'"), {"at": at})
        # a cash shift closed 700 short against a tolerance of 100
        db.execute(text("UPDATE app_settings SET shift_variance_tolerance = 100"))
        db.add(CashShift(shift_no="LP-SHIFT-1", user_id=ids["lp_cash"], status="closed", opening_float=500,
                         opened_at=at, closed_at=at + timedelta(hours=6), counted_cash=1800, expected_cash=2500,
                         variance=-700, over_tolerance=True))
        db.commit()
    return {**hdr, "ids": ids, "burger": burger, "day_orders": day_orders}


@pytest.fixture(autouse=True)
def clean_scans(client):
    yield
    with SessionLocal() as db:
        db.execute(delete(Alert).where(Alert.kind != "kitchen_delay"))
        db.execute(delete(LossScan))
        db.commit()


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "")


def _scan(client, headers, day=DAY):
    r = client.post(f"{BASE}/scan", headers=headers, json={"business_date": day.isoformat()})
    assert r.status_code == 200, r.text
    return r.json()


def _alerts(client, headers, **params):
    r = client.get(BASE, headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _by_kind(body) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for a in body["alerts"]:
        out.setdefault(a["kind"], []).append(a)
    return out


# --------------------------------------------------------------------------- the shared rule

def test_brief_and_loss_prevention_share_one_rule():
    assert insights._compare_staff is staff_rules.compare_staff and insights._by_staff is staff_rules.by_staff
    assert staff_rules.is_unusual(2, 0, 0) and not staff_rules.is_unusual(1, 999, 0)
    assert staff_rules.is_unusual(3, 200, 100) and not staff_rules.is_unusual(3, 199, 100)


# --------------------------------------------------------------------------- the scan (no AI)

def test_scan_raises_staff_and_cash_alerts(client, lp_env, no_key):
    body = _scan(client, lp_env["lp_mgr"])
    scan = body["last_scan"]
    assert scan["status"] == "ok" and scan["business_date"] == DAY.isoformat() and scan["trigger"] == "manual"
    assert scan["ai_status"] == "off" and scan["requested_by_name"] == "lp_mgr name"
    kinds = _by_kind(_alerts(client, lp_env["lp_mgr"], category="loss"))

    disc = kinds["discount"][0]
    assert disc["staff_name"] == "lp_cash name" and disc["facts"]["count"] == 2 and disc["facts"]["value"] == 100
    assert disc["facts"]["usual_daily_value"] == 0 and disc["status"] == "open" and disc["category"] == "loss"
    assert disc["link"]["href"] == "/reports/discounts?date_from=2020-06-16&date_to=2020-06-16"
    assert "lp_cash name: 2 discounts" in disc["summary"] and disc["explanation"] == ""

    void = kinds["void"][0]
    assert void["staff_name"] == "lp_cash name" and void["facts"]["count"] == 2 and void["facts"]["value"] == 1000
    refund = kinds["refund"][0]
    assert refund["staff_name"] == "lp_mgr name" and refund["facts"]["count"] == 2 and refund["facts"]["value"] == 400
    assert refund["link"]["href"].startswith("/audit?action=order.payment_delete&date_from=2020-06-16")

    cash = kinds["cash_shift"][0]
    assert cash["severity"] == "critical" and cash["staff_name"] == "lp_cash name"
    assert cash["facts"]["over_short"] == -700 and cash["facts"]["tolerance"] == 100
    assert "short by" in cash["title"] and cash["link"]["href"] == "/shifts"

    # the morning brief for the next morning flags the same people
    brief = insights.staff_exceptions_data(DAY + timedelta(days=1))
    assert [r["staff"] for r in brief["discounts_by_staff"] if r["flagged"]] == ["lp_cash name"]

    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.action == "loss_scan.run").order_by(AuditLog.id.desc())).first()
        assert row.user_name == "lp_mgr name" and row.source == "system" and "2020-06-16" in row.summary


def test_rescan_updates_open_alerts_and_keeps_dismissed(client, lp_env, no_key):
    _scan(client, lp_env["lp_mgr"])
    kinds = _by_kind(_alerts(client, lp_env["lp_mgr"]))
    disc_id = kinds["discount"][0]["id"]
    r = client.post(f"{BASE}/{disc_id}/dismiss", headers=lp_env["lp_mgr"], json={"reason": "Manager's promo for regulars"})
    assert r.status_code == 200, r.text
    second = _scan(client, lp_env["lp_mgr"])["last_scan"]
    assert second["new_alerts"] == 0  # nothing duplicated
    with SessionLocal() as db:
        rows = db.scalars(select(Alert).where(Alert.kind == "discount")).all()
        assert len(rows) == 1 and rows[0].status == "dismissed"
    assert all(a["kind"] != "discount" for a in _alerts(client, lp_env["lp_mgr"])["alerts"])


def test_quiet_day_raises_nothing(client, lp_env, no_key):
    body = _scan(client, lp_env["lp_mgr"], DAY - timedelta(days=3))
    assert body["last_scan"]["findings"] == 0 and body["last_scan"]["status"] == "ok"
    assert client.post(f"{BASE}/scan", headers=lp_env["lp_mgr"],
                       json={"business_date": "2999-01-01"}).status_code == 400


# --------------------------------------------------------------------------- ingredient variance

@pytest.fixture(scope="module")
def var_env(client, admin, lp_env):
    unit = client.post("/api/inventory/units", headers=admin, json={"name": "LP Kilo", "abbreviation": "lpkg"}).json()
    patty = client.post("/api/inventory/items", headers=admin, json={"name": "LP Patty", "unit_id": unit["id"]}).json()
    cat = client.post("/api/menu/categories", headers=admin, json={"name": "LP Grill"}).json()
    dish = client.post("/api/menu/items", headers=admin, json={"category_id": cat["id"], "name": "LP Burger", "price": 300}).json()
    with SessionLocal() as db:
        db.add(RecipeLine(menu_item_id=dish["id"], inventory_item_id=patty["id"], quantity=Decimal("0.1")))
        db.execute(text("UPDATE inventory_items SET avg_cost = 1000 WHERE id = :i"), {"i": patty["id"]})
        db.commit()
    # 10 burgers sold on the day: recipes expect 1 kg of patty
    order = _order(client, admin, dish["id"], 10)
    _move([order["id"]], DAY, hour=20)
    return {"patty": patty["id"], "dish": dish["id"]}


def _movement(item_id, mtype, qty, day=DAY):
    return StockMovement(item_id=item_id, location="kitchen", movement_type=mtype, quantity=Decimal(str(qty)),
                         unit_cost=1000, balance_after=0, movement_date=day, ref_type="test", ref_no="LP")


def test_ingredient_variance_issue_and_recipe_modes(lp_env, var_env):
    patty = var_env["patty"]
    with SessionLocal() as db:
        db.add(_movement(patty, "issue_in", 1.5))  # 1.5 kg issued for 1 kg of sales: 50% more
        db.commit()
    try:
        rows = {r["item"]: r for r in lp.variance_rows(DAY, 15)}
        v = rows["LP Patty"]
        assert v["inventory_mode"] == "issue" and v["expected_use"] == 1 and v["actual_use"] == 1.5
        assert v["variance"] == 0.5 and v["variance_pct"] == 50 and v["variance_value"] == 500
        assert v["date_from"] == "2020-06-10" and v["date_to"] == "2020-06-16"
        assert "LP Patty" not in {r["item"] for r in lp.variance_rows(DAY, 60)}  # under a 60% limit

        # recipe mode: recipes deducted what was sold, plus 0.3 kg written off as wastage = 30% more
        with SessionLocal() as db:
            db.execute(text("UPDATE app_settings SET inventory_mode = 'recipe'"))
            db.add(_movement(patty, "sale", -1))
            db.add(StockAdjustment(adjustment_date=DAY, item_id=patty, location="kitchen", reason="wastage",
                                   quantity=Decimal("-0.3"), unit_cost=1000, value=-300))
            db.add(StockAdjustment(adjustment_date=DAY, item_id=patty, location="kitchen", reason="opening",
                                   quantity=Decimal("5"), unit_cost=1000, value=5000))  # not use
            db.commit()
        v = {r["item"]: r for r in lp.variance_rows(DAY, 15)}["LP Patty"]
        assert v["inventory_mode"] == "recipe" and v["recorded_use"] == 1 and v["adjusted_out"] == 0.3
        assert v["adjusted_out_by_reason"] == {"wastage": 0.3} and v["variance_pct"] == 30
        found = lp.variance_findings(DAY, 15, "Rs")[0]
        assert found["kind"] == "ingredient_variance" and found["severity"] == "critical"  # 30% >= 2 x 15%
        assert found["link"] == "variance_report"
        assert lp.link_for("variance_report", DAY)["href"] == (
            "/reports/ingredient-variance?date_from=2020-06-10&date_to=2020-06-16")
    finally:
        with SessionLocal() as db:
            db.execute(text("UPDATE app_settings SET inventory_mode = 'issue'"))
            db.execute(delete(StockMovement).where(StockMovement.ref_no == "LP"))
            db.execute(delete(StockAdjustment).where(StockAdjustment.item_id == patty))
            db.commit()


def test_variance_keeps_one_alert_per_item_over_the_rolling_week(lp_env, var_env):
    from app.database import SessionLocal as S

    def finding(day, pct=50.0):
        return {"key": f"ingredient_variance:LP Roll:{day.isoformat()}", "kind": "ingredient_variance",
                "category": "loss", "severity": "warning", "staff_name": "", "link": "variance_report",
                "title": f"LP Roll {pct}%", "summary": "s", "facts": {"item": "LP Roll", "variance_pct": pct}}

    with S() as db:
        assert lp.store_findings(db, None, DAY, [finding(DAY)]) == (1, 1)
        # the next day flags it again for the overlapping week: the open alert moves on, nothing new
        nxt = DAY + timedelta(days=1)
        assert lp.store_findings(db, None, nxt, [finding(nxt, 60.0)]) == (1, 0)
        rows = [a for a in db.scalars(select(Alert).where(Alert.kind == "ingredient_variance"))
                if a.facts_dict.get("item") == "LP Roll"]
        assert len(rows) == 1 and rows[0].business_date == nxt and rows[0].title == "LP Roll 60.0%"
        # an older week than the open alert is skipped
        assert lp.store_findings(db, None, DAY - timedelta(days=1), [finding(DAY - timedelta(days=1))]) == (0, 0)
        # once dismissed, it isn't raised again for an overlapping week, but is for a later, separate one
        rows[0].status = "dismissed"
        db.flush()
        assert lp.store_findings(db, None, nxt + timedelta(days=3), [finding(nxt + timedelta(days=3))]) == (0, 0)
        later = nxt + timedelta(days=lp.VARIANCE_DAYS)
        assert lp.store_findings(db, None, later, [finding(later)]) == (1, 1)
        db.rollback()


# --------------------------------------------------------------------------- staffing

def test_staffing_note(client, lp_env):
    burger = lp_env["burger"]
    day = DAY - timedelta(days=7)
    with SessionLocal() as db:
        assert ops_monitor.staffing_facts(db, day, 4, 5) is None  # nobody on the roster: no note
        start = datetime(day.year, day.month, day.day, 12, 0, tzinfo=TZ)
        db.add(RosterShift(user_id=lp_env["ids"]["lp_cook"], shift_date=day, start_at=start,
                           end_at=start + timedelta(hours=2), status="published"))
        db.commit()
    orders = [_order(client, lp_env["lp_mgr"], burger, 1) for _ in range(6)]
    _move([o["id"] for o in orders], day, hour=12, minute=10)
    with SessionLocal() as db:
        f = ops_monitor.staffing_facts(db, day, 4, 5)
        assert f["busiest_hour"] == "12:00-13:00" and f["busiest_hour_orders"] == 6
        short = f["short_staffed_hours"]
        assert short == [{"hour": "12:00-13:00", "orders": 6, "staff_scheduled": 1, "orders_per_person": 6.0,
                          "short_staffed": True}]
        assert ops_monitor.staffing_facts(db, day, 8, 5)["short_staffed_hours"] == []  # 6 is within 8 per person
        found = lp.staffing_finding(db, day, 4)
        assert found["kind"] == "staffing" and found["category"] == "operations" and found["severity"] == "info"
        assert "12:00-13:00" in found["summary"] and found["link"] == "staff_schedule"
        db.execute(delete(RosterShift).where(RosterShift.shift_date == day))
        db.commit()


# --------------------------------------------------------------------------- kitchen delays

def _send(client, headers, item_id):
    r = client.post("/api/orders", headers=headers, json={"order_type": "takeaway", "send_to_kitchen": True,
                                                          "items": [{"menu_item_id": item_id, "quantity": 2}]})
    assert r.status_code == 201, r.text
    return r.json()


def _age(order_id, minutes):
    with SessionLocal() as db:
        db.execute(text("UPDATE order_items SET sent_at = now() - make_interval(mins => :m) WHERE order_id = :o"),
                   {"m": minutes, "o": order_id})
        db.commit()


def _kitchen_alert(order_no):
    with SessionLocal() as db:
        return [a for a in db.scalars(select(Alert).where(Alert.kind == "kitchen_delay"))
                if json.loads(a.facts)["order_no"] == order_no]


def test_kitchen_delays_are_raised_escalated_and_cleared(client, lp_env, no_key):
    order = _send(client, lp_env["lp_mgr"], lp_env["burger"])
    _age(order["id"], 5)
    late = client.get("/api/kitchen/delays", headers=lp_env["lp_cook"]).json()
    assert late["threshold_minutes"] == 20 and order["order_no"] not in {t["order_no"] for t in late["late"]}

    _age(order["id"], 25)
    late = client.get("/api/kitchen/delays", headers=lp_env["lp_cook"]).json()
    mine = [t for t in late["late"] if t["order_no"] == order["order_no"]]
    assert len(mine) == 1 and mine[0]["minutes"] >= 25 and mine[0]["items_waiting"] == 2
    assert mine[0]["severity"] == "warning" and mine[0]["label"] == "Take-away"
    [alert] = _kitchen_alert(order["order_no"])
    assert alert.status == "open" and alert.category == "operations" and alert.link == "kitchen"

    # the managers' screen shows it with its live waiting time; at twice the limit it becomes critical
    _age(order["id"], 45)
    listed = [a for a in _alerts(client, lp_env["lp_mgr"], category="operations")["alerts"] if a["id"] == alert.id]
    assert listed[0]["severity"] == "critical" and listed[0]["waiting_minutes"] >= 45
    assert listed[0]["link"]["href"] == "/kitchen"

    # the kitchen finishes it: cleared by itself
    r = client.patch(f"/api/kitchen/tickets/{order['id']}/1", headers=lp_env["lp_cook"], json={"status": "ready"})
    assert r.status_code == 200, r.text
    client.get("/api/kitchen/delays", headers=lp_env["lp_cook"])
    [alert] = _kitchen_alert(order["order_no"])
    assert alert.status == "resolved" and alert.resolved_at is not None


def test_kitchen_delay_limit_from_settings(client, admin, lp_env):
    order = _send(client, lp_env["lp_mgr"], lp_env["burger"])
    _age(order["id"], 12)
    with SessionLocal() as db:
        db.execute(text("UPDATE app_settings SET kitchen_delay_minutes = 10"))
        db.commit()
    try:
        late = client.get("/api/kitchen/delays", headers=lp_env["lp_cook"]).json()
        assert late["threshold_minutes"] == 10 and order["order_no"] in {t["order_no"] for t in late["late"]}
        with SessionLocal() as db:
            db.execute(text("UPDATE app_settings SET kitchen_delay_minutes = 0"))  # off
            db.commit()
        late = client.get("/api/kitchen/delays", headers=lp_env["lp_cook"]).json()
        assert late == {"threshold_minutes": 0, "late": []}
        assert all(a.status == "resolved" for a in _kitchen_alert(order["order_no"]))
    finally:
        with SessionLocal() as db:
            db.execute(text("UPDATE app_settings SET kitchen_delay_minutes = 20"))
            db.commit()
        client.patch(f"/api/kitchen/tickets/{order['id']}/1", headers=lp_env["lp_cook"], json={"status": "served"})


def test_late_tickets_split_by_station(client, admin, lp_env):
    from app.device_models import KitchenStation, StationCategory

    cat = client.post("/api/menu/categories", headers=admin, json={"name": "LP Bar"}).json()
    drink = client.post("/api/menu/items", headers=admin, json={"category_id": cat["id"], "name": "LP Lassi", "price": 100}).json()
    with SessionLocal() as db:
        st = KitchenStation(name="LP Bar Station")
        db.add(st)
        db.flush()
        db.add(StationCategory(station_id=st.id, category_id=cat["id"]))
        db.commit()
        st_id = st.id
    r = client.post("/api/orders", headers=lp_env["lp_mgr"], json={"order_type": "takeaway", "send_to_kitchen": True,
                    "items": [{"menu_item_id": lp_env["burger"], "quantity": 1}, {"menu_item_id": drink["id"], "quantity": 3}]})
    order = r.json()
    _age(order["id"], 30)
    try:
        with SessionLocal() as db:
            mine = [t for t in ops_monitor.late_tickets(db, 20) if t["order_no"] == order["order_no"]]
        assert sorted((t["station_name"], t["items_waiting"]) for t in mine) == [("", 1), ("LP Bar Station", 3)]
        assert {ops_monitor.kitchen_key(t) for t in mine} == {
            f"kitchen_delay:{order['id']}:1:0", f"kitchen_delay:{order['id']}:1:{st_id}"}
    finally:
        client.patch(f"/api/kitchen/tickets/{order['id']}/1", headers=lp_env["lp_cook"], json={"status": "served"})
        client.get("/api/kitchen/delays", headers=lp_env["lp_cook"])
        with SessionLocal() as db:
            db.execute(delete(StationCategory).where(StationCategory.station_id == st_id))
            db.execute(delete(KitchenStation).where(KitchenStation.id == st_id))
            db.commit()


# --------------------------------------------------------------------------- alert actions and access

def test_alert_actions_are_audited(client, lp_env, no_key):
    _scan(client, lp_env["lp_mgr"])
    a = _by_kind(_alerts(client, lp_env["lp_mgr"]))["void"][0]
    m = lp_env["lp_mgr"]
    r = client.post(f"{BASE}/{a['id']}/acknowledge", headers=m)
    assert r.status_code == 200 and r.json()["status"] == "acknowledged" and r.json()["acknowledged_by_name"] == "lp_mgr name"
    assert client.post(f"{BASE}/{a['id']}/acknowledge", headers=m).status_code == 400
    assert client.post(f"{BASE}/{a['id']}/dismiss", headers=m, json={"reason": ""}).status_code == 422
    r = client.post(f"{BASE}/{a['id']}/dismiss", headers=m, json={"reason": "Customer sent food back, checked CCTV"})
    body = r.json()
    assert body["status"] == "dismissed" and body["dismiss_reason"] == "Customer sent food back, checked CCTV"
    assert body["dismissed_by_name"] == "lp_mgr name"
    assert a["id"] in {x["id"] for x in _alerts(client, m, status="dismissed")["alerts"]}
    r = client.post(f"{BASE}/{a['id']}/reopen", headers=m)
    assert r.json()["status"] == "open" and r.json()["dismiss_reason"] == ""
    assert client.post(f"{BASE}/999999/acknowledge", headers=m).status_code == 404
    with SessionLocal() as db:
        rows = db.scalars(select(AuditLog).where(AuditLog.entity_type == "alert", AuditLog.entity_id == str(a["id"]))
                          .order_by(AuditLog.id)).all()
        assert [r.action for r in rows] == ["alert.acknowledge", "alert.dismiss", "alert.reopen"]
        assert "checked CCTV" in rows[1].summary and json.loads(rows[1].before)["status"] == "acknowledged"


def test_access(client, lp_env):
    assert client.get(BASE, headers=lp_env["lp_cash"]).status_code == 403
    assert client.post(f"{BASE}/scan", headers=lp_env["lp_cash"], json={}).status_code == 403
    assert client.get("/api/kitchen/delays", headers=lp_env["lp_cash"]).status_code == 200  # kitchen.view
    me = client.get("/api/auth/me", headers=lp_env["lp_mgr"]).json()
    assert "alerts.view" in me["permissions"]
    summary = client.get(f"{BASE}/summary", headers=lp_env["lp_mgr"]).json()
    assert set(summary) >= {"open", "acknowledged", "dismissed", "resolved", "loss_active", "operations_active"}


def test_alerts_never_change_orders_stock_or_cash(client, lp_env, no_key):
    def snapshot():
        with SessionLocal() as db:
            return [db.execute(text(q)).all() for q in (
                "SELECT id, status, total, discount_amount, paid_amount FROM orders ORDER BY id",
                "SELECT id, status FROM order_items ORDER BY id",
                "SELECT id, store_qty, kitchen_qty FROM inventory_items ORDER BY id",
                "SELECT id, status, variance FROM cash_shifts ORDER BY id",
                "SELECT count(*) FROM payments")]

    before = snapshot()
    _scan(client, lp_env["lp_mgr"])
    a = _alerts(client, lp_env["lp_mgr"])["alerts"][0]
    client.post(f"{BASE}/{a['id']}/dismiss", headers=lp_env["lp_mgr"], json={"reason": "Looked into it"})
    assert snapshot() == before


# --------------------------------------------------------------------------- the agent (scripted model)

def _script(monkeypatch, steps):
    model = ScriptedModel(steps)
    monkeypatch.setattr(lp, "get_model", lambda: model)
    return model


def _outputs(call) -> list[dict]:
    return [json.loads(i["output"]) for i in call.input if isinstance(i, dict) and i.get("type") == "function_call_output"]


def _pending_ids():
    with SessionLocal() as db:
        return {a.kind: a.id for a in db.scalars(select(Alert).where(Alert.kind != "kitchen_delay"))}


def test_agent_explanations_are_checked(client, lp_env, with_key, monkeypatch):
    # the alert ids exist only once the scan has stored them, so the replies are built when the model is called
    def bad(_call):
        ids = _pending_ids()
        return [function_call("save_explanations", {"explanations": [
            {"alert_id": ids["discount"], "explanation": "lp_cash name gave 9 discounts worth Rs 5,000."},
            {"alert_id": ids["cash_shift"], "explanation": "The shift was Rs 700 short against Rs 100 allowed."}]},
            call_id="s1")]

    def good(_call):
        ids = _pending_ids()
        return [function_call("save_explanations", {"explanations": [
            {"alert_id": ids["discount"], "explanation": "2 discounts worth Rs 100 in one day, with none in the "
             "previous 28 days. Check who approved them."},
            {"alert_id": ids["cash_shift"], "explanation": "The shift was Rs 700 short against Rs 100 allowed."}]},
            call_id="s2")]

    model = _script(monkeypatch, [[function_call("get_alerts", {}, call_id="g1")],
                                  ModelStep.respond(bad), ModelStep.respond(good)])
    body = _scan(client, lp_env["lp_mgr"])
    scan = body["last_scan"]
    assert scan["ai_status"] == "ok" and scan["explained"] == 2, scan
    model.assert_complete()
    first_try = _outputs(model.calls[2])[-1]
    assert "Not saved" in first_try["error"] and "5,000" in first_try["error"]
    kinds = _by_kind(_alerts(client, lp_env["lp_mgr"]))
    assert kinds["discount"][0]["explanation"].startswith("2 discounts worth Rs 100")
    assert kinds["discount"][0]["explained_by"] == "Loss Prevention Agent"
    assert kinds["void"][0]["explanation"] == ""  # not explained: the app's summary is shown
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.action == "loss_scan.run").order_by(AuditLog.id.desc())).first()
        assert row.source == "agent" and row.agent == "Loss Prevention Agent" and "2 explained by AI" in row.summary


def test_explanations_before_reading_and_for_other_alerts_are_refused():
    ctx = lp.ExplainContext(alerts=[{"alert_id": 1, "facts": {"count": 2}, "date": "2020-06-16", "app_summary": ""}],
                            numbers={1: {2.0, 2020.0, 6.0, 16.0}})
    out = lp.publish(ctx, [lp.ExplanationIn(alert_id=1, explanation="2 of them.")])
    assert "get_alerts first" in out["error"] and ctx.attempts == 0
    ctx.read = True
    out = lp.publish(ctx, [lp.ExplanationIn(alert_id=7, explanation="2 of them.")])
    assert "no alert 7" in out["error"]
    out = lp.publish(ctx, [lp.ExplanationIn(alert_id=1, explanation="2 of them on 16 June 2020.")])
    assert out == {"ok": True, "saved": 1, "dropped": 0} and ctx.published == {1: "2 of them on 16 June 2020."}


def test_ai_failure_keeps_the_alerts(client, lp_env, with_key, monkeypatch):
    def offline():
        raise openai.APIConnectionError(request=httpx.Request("POST", "https://api.example.invalid"))

    monkeypatch.setattr(lp, "get_model", offline)
    scan = _scan(client, lp_env["lp_mgr"])["last_scan"]
    assert scan["status"] == "ok" and scan["ai_status"] == "error" and "Couldn't reach the AI provider" in scan["error"]
    kinds = _by_kind(_alerts(client, lp_env["lp_mgr"]))
    assert {"discount", "void", "refund", "cash_shift"} <= set(kinds)
    assert all(a["explanation"] == "" and a["summary"] for a in kinds["discount"])


# --------------------------------------------------------------------------- one at a time, schedule, settings

def test_one_scan_at_a_time(client, lp_env, no_key):
    with SessionLocal() as db:
        db.add(LossScan(business_date=DAY, trigger="scheduled", status="running", findings=0, new_alerts=0,
                        explained=0, ai_status="off", error=""))
        db.commit()
    r = client.post(f"{BASE}/scan", headers=lp_env["lp_mgr"], json={})
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    with SessionLocal() as db:
        db.execute(text("UPDATE loss_scans SET started_at = now() - interval '1 hour'"))
        db.commit()
    scan_id = lp.claim_scan("manual", None, DAY)
    with SessionLocal() as db:
        statuses = {s.id: (s.status, s.error) for s in db.scalars(select(LossScan))}
    assert statuses[scan_id][0] == "running" and ("error", "The scan was interrupted.") in statuses.values()


def test_schedule(client, admin, lp_env, no_key):
    s = client.get("/api/settings", headers=admin).json()
    assert s["loss_scan_enabled"] is True and s["loss_scan_time"] == "05:00" and s["kitchen_delay_minutes"] == 20
    assert s["variance_alert_pct"] == 15 and s["staffing_orders_per_person"] == 8
    early = datetime(2020, 6, 17, 4, 59, tzinfo=TZ)
    late = datetime(2020, 6, 17, 5, 1, tzinfo=TZ)
    with SessionLocal() as db:
        assert lp.scheduled_due(db, early) is None
        assert lp.scheduled_due(db, late) == DAY  # scans yesterday; needs no AI
    import asyncio

    asyncio.run(lp.run_scan("scheduled", None, DAY))
    with SessionLocal() as db:
        assert lp.scheduled_due(db, late) is None  # already scanned
        db.execute(text("UPDATE loss_scans SET status = 'error', started_at = :t"), {"t": late - timedelta(minutes=10)})
        db.commit()
        assert lp.scheduled_due(db, late) is None  # failed 10 minutes ago: retried after 30 minutes
        assert lp.scheduled_due(db, late + timedelta(minutes=45)) == DAY
        db.execute(text("UPDATE app_settings SET loss_scan_enabled = false"))
        db.commit()
        assert lp.scheduled_due(db, late + timedelta(hours=2)) is None
        db.execute(text("UPDATE app_settings SET loss_scan_enabled = true"))
        db.commit()
    r = client.put("/api/settings", headers=admin, json={**s, "kitchen_delay_minutes": 300})
    assert r.status_code == 422


def test_migration_matches_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.database import Base, engine

    ours = {"'alerts'", "'loss_scans'", "loss_scan_", "variance_alert_pct", "kitchen_delay_minutes",
            "staffing_orders_per_person"}
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    mine = [d for d in diffs if any(t in repr(d) for t in ours)]
    assert mine == []
