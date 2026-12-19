"""AI morning brief (Insights Agent). Uses a scripted model, so no API key is needed.

The brief is generated for a fixed morning in 2020, with orders moved back to that period, so the figures
don't mix with orders other tests create today."""

import json
from datetime import date, datetime, timedelta

import httpx
import openai
import pytest
from agents.testing import ScriptedModel, function_call
from sqlalchemy import delete, select, text

from app import insights
from app.config import settings
from app.database import SessionLocal
from app.insight_models import InsightRun
from app.models import AuditLog
from app.utils import TZ
from tests.conftest import login

BASE = "/api/insights"
BRIEF = date(2020, 3, 11)  # a Wednesday: reviews Tuesday 2020-03-10 against Tuesday 2020-03-03
YDAY, LAST_WEEK = BRIEF - timedelta(days=1), BRIEF - timedelta(days=8)


def _order(client, headers, item_id, qty, discount=None, void=False):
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
    r = client.post(f"/api/orders/{order['id']}/complete", headers=headers,
                    json={"payments": [{"method": "cash", "amount": order["total"]}]})
    assert r.status_code == 200, r.text
    return r.json()


def _move(order_ids, day: date, hour: int = 13):
    at = datetime(day.year, day.month, day.day, hour, 0, tzinfo=TZ)
    with SessionLocal() as db:
        db.execute(text("UPDATE orders SET created_at = :at, completed_at = :at WHERE id = ANY(:ids)"),
                   {"at": at, "ids": list(order_ids)})
        db.execute(text("UPDATE order_items SET created_at = :at WHERE order_id = ANY(:ids)"),
                   {"at": at, "ids": list(order_ids)})
        db.commit()


@pytest.fixture(scope="module")
def ins_env(client, admin, setup_data):
    users = (("in_mgr", "manager"), ("in_cash", "cashier"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": f"{username} name",
                                                            "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    hdr = {u: login(client, u, "secret123") for u, _ in users}
    burger = setup_data["burger"]["id"]
    # yesterday: 4 orders taken by the cashier, two of them with a discount (unusual: none in the 28 days before)
    yday = [_order(client, hdr["in_cash"], burger, 2),
            _order(client, hdr["in_cash"], burger, 1, discount=50),
            _order(client, hdr["in_cash"], burger, 1, discount=40),
            _order(client, hdr["in_cash"], burger, 2, void=True)]  # 1 of the 2 voided
    # same weekday last week: one order
    last = [_order(client, admin, burger, 1)]
    _move([o["id"] for o in yday], YDAY)
    _move([o["id"] for o in last], LAST_WEEK)
    # an ingredient below its reorder level
    unit = client.post("/api/inventory/units", headers=admin, json={"name": "IN Litre", "abbreviation": "inl"}).json()
    oil = client.post("/api/inventory/items", headers=admin, json={"name": "IN Oil", "unit_id": unit["id"], "reorder_level": 8}).json()
    return {"yday": yday, "last": last, "oil": oil, **hdr}


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    monkeypatch.setattr(insights, "today", lambda: BRIEF)


@pytest.fixture(autouse=True)
def clean_runs():
    yield
    with SessionLocal() as db:
        db.execute(delete(InsightRun))
        db.commit()


def _script(monkeypatch, steps):
    model = ScriptedModel(steps)
    monkeypatch.setattr(insights, "get_model", lambda: model)
    return model


def _outputs(call) -> list[dict]:
    return [json.loads(i["output"]) for i in call.input if isinstance(i, dict) and i.get("type") == "function_call_output"]


READ_ALL = [function_call("get_sales_comparison", {}, call_id="r1"),
            function_call("get_stock_to_reorder", {}, call_id="r2"),
            function_call("get_staff_exceptions", {}, call_id="r3")]


def _card(title, detail, kind="sales", severity="info", action="daily_sales_report"):
    return {"kind": kind, "severity": severity, "title": title, "detail": detail, "action": action}


# --------------------------------------------------------------------------- the facts the agent reads

def test_tools_compute_the_comparisons(ins_env):
    sales = insights.sales_comparison_data(BRIEF)
    y, lw = sales["yesterday"], sales["same_weekday_last_week"]
    assert y["date"] == "2020-03-10" and y["weekday"] == "Tuesday" and y["orders"] == 4
    assert lw["date"] == "2020-03-03" and lw["orders"] == 1
    expected_total = round(sum(o["total"] for o in ins_env["yday"]), 2)
    assert y["total_sales"] == expected_total and y["discounts"] == 90
    ch = sales["change"]["total_sales"]
    assert ch["difference"] == round(expected_total - lw["total_sales"], 2) and ch["direction"] == "up"
    assert ch["pct"] == round((expected_total - lw["total_sales"]) * 100 / lw["total_sales"], 1)
    assert sales["top_items_yesterday"][0]["item"] == "Burger" and sales["top_items_yesterday"][0]["qty"] == 5

    staff = insights.staff_exceptions_data(BRIEF)
    disc = {r["staff"]: r for r in staff["discounts_by_staff"]}
    assert disc["in_cash name"]["count"] == 2 and disc["in_cash name"]["value"] == 90
    assert disc["in_cash name"]["flagged"] is True and disc["in_cash name"]["usual_daily_value"] == 0
    assert staff["baseline"]["days"] == 28
    voids = staff["voids_and_cancellations_by_order_taker"]
    assert [(v["staff"], v["count"], v["value"], v["flagged"]) for v in voids] == [("in_cash name", 1, 500, False)]
    assert staff["cash_shifts"] == []

    stock = insights.stock_to_reorder_data()
    oil = next(i for i in stock["items"] if i["item"] == "IN Oil")
    assert oil["store_qty"] == 0 and oil["reorder_level"] == 8 and oil["pending_ai_proposal"] is None


def test_staff_rule_needs_double_the_usual_day():
    base = {"Ali": {"count": 56, "value": 2800.0}}  # 2 a day worth 100 on average
    rows = insights._compare_staff({"Ali": {"count": 3, "value": 150.0}}, base)
    assert rows[0]["flagged"] is False and rows[0]["usual_daily_value"] == 100 and rows[0]["times_usual_value"] == 1.5
    rows = insights._compare_staff({"Ali": {"count": 3, "value": 250.0}}, base)
    assert rows[0]["flagged"] is True and "2.5x" in rows[0]["why"]
    rows = insights._compare_staff({"Sara": {"count": 1, "value": 999.0}}, base)
    assert rows[0]["flagged"] is False  # a single entry is never "unusual"


def test_grounding_check():
    seen: set[float] = set()
    insights.collect_numbers({"total": 12345.67, "pct": -12.4, "date": "2020-03-10", "rows": [{"qty": 4}]}, seen)
    ok = "Sales were Rs 12,345.67 (Rs 12,346), down 12.4% (about 12%) on 10 March 2020; 4 burgers."
    assert insights.ungrounded_numbers(ok, seen) == []
    assert insights.ungrounded_numbers("Sales were Rs 15,000 and 7 orders.", seen) == ["15,000", "7"]


def test_action_links_are_built_by_the_app():
    assert insights.action_link("daily_sales_report", BRIEF) == {
        "key": "daily_sales_report", "label": "Open Daily Sales", "verb": "open",
        "href": "/reports/daily-sales?date_from=2020-03-03&date_to=2020-03-10"}
    assert insights.action_link("approvals", BRIEF)["href"] == "/approvals"
    assert insights.action_link("none", BRIEF) is None and insights.action_link("https://evil", BRIEF) is None


# --------------------------------------------------------------------------- access and "off"

def test_access_and_not_configured(client, admin, ins_env):
    assert client.get(BASE, headers=ins_env["in_cash"]).status_code == 403
    assert client.post(f"{BASE}/refresh", headers=ins_env["in_cash"]).status_code == 403
    body = client.get(BASE, headers=ins_env["in_mgr"]).json()
    assert body["configured"] is False and body["enabled"] is True and body["schedule_time"] == "07:00"
    assert body["latest"] is None and body["running"] is False
    r = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"])
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]
    # without a key the scheduler never starts a run
    with SessionLocal() as db:
        assert insights.scheduled_due(db, datetime(2020, 3, 11, 9, 0, tzinfo=TZ)) is None


# --------------------------------------------------------------------------- a full run

def test_refresh_publishes_a_checked_brief(client, admin, ins_env, with_key, monkeypatch):
    total = insights.sales_comparison_data(BRIEF)["yesterday"]["total_sales"]
    model = _script(monkeypatch, [
        READ_ALL,
        [function_call("publish_brief", {
            "headline": "A busier Tuesday than last week.",
            "insights": [
                _card("Tuesday sales up on last week", f"4 orders and Rs {total:,.2f} in sales against 1 order last Tuesday.",
                      severity="good"),
                _card("Order IN Oil", "IN Oil is at 0 against a reorder level of 8 and nothing is on order.",
                      kind="stock", severity="warning", action="inventory_agent"),
                _card("Unusual discounts by in_cash name", "2 discounts worth Rs 90 yesterday; none in the 28 days before.",
                      kind="staff", severity="warning", action="discounts_report"),
            ],
        }, call_id="p1")],
    ])
    r = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"])
    assert r.status_code == 200, r.text
    model.assert_complete()  # stops as soon as the brief is published
    body = r.json()
    latest = body["latest"]
    assert latest["status"] == "ok" and latest["trigger"] == "manual" and latest["brief_date"] == "2020-03-11"
    assert latest["requested_by_name"] == "in_mgr name" and latest["dropped"] == 0
    assert latest["headline"] == "A busier Tuesday than last week."
    assert [i["kind"] for i in latest["insights"]] == ["sales", "stock", "staff"]
    assert latest["insights"][1]["action"]["href"] == "/approvals" and latest["insights"][1]["action"]["verb"] == "do"
    assert latest["insights"][2]["action"]["href"] == "/reports/discounts?date_from=2020-03-10&date_to=2020-03-10"
    assert body["last_error"] is None and body["running"] is False

    # what the model read: the three tools' facts
    read = _outputs(model.calls[1])
    assert read[0]["yesterday"]["orders"] == 4 and "items" in read[1] and "discounts_by_staff" in read[2]

    # the same brief for the dashboard, and one audit entry by the agent
    assert client.get(BASE, headers=ins_env["in_mgr"]).json()["latest"]["id"] == latest["id"]
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.action == "ai_insights.run").order_by(AuditLog.id.desc())).first()
        assert row.source == "agent" and row.agent == "Insights Agent" and row.user_name == "in_mgr name"
        assert "3 insights" in row.summary


def test_invented_figures_are_refused_then_dropped(client, ins_env, with_key, monkeypatch):
    bad = _card("Sales doubled", "Sales hit Rs 99,999 yesterday.")
    good = _card("4 orders yesterday", "There were 4 orders against 1 last Tuesday.")
    model = _script(monkeypatch, [
        READ_ALL,
        [function_call("publish_brief", {"headline": "Brief", "insights": [bad, good]}, call_id="p1")],
        [function_call("publish_brief", {"headline": "Brief", "insights": [bad, good]}, call_id="p2")],
        [function_call("publish_brief", {"headline": "Up 777%", "insights": [bad, good]}, call_id="p3")],
    ])
    r = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"])
    assert r.status_code == 200, r.text
    first_try = _outputs(model.calls[2])[-1]
    assert "Not published" in first_try["error"] and "99,999" in first_try["error"]
    latest = r.json()["latest"]
    # the third try keeps only the checked insight; the unchecked headline is blanked
    assert [i["title"] for i in latest["insights"]] == ["4 orders yesterday"]
    assert latest["dropped"] == 1 and latest["headline"] == ""


def test_publishing_before_reading_is_refused():
    ctx = insights.InsightsContext(brief_date=BRIEF)
    out = insights.publish(ctx, "x", [insights.InsightIn(**_card("t", "d"))])
    assert "first" in out["error"] and ctx.published is None and ctx.attempts == 0


def test_provider_failure_is_stored_and_shown(client, ins_env, with_key, monkeypatch):
    def offline():
        raise openai.APIConnectionError(request=httpx.Request("POST", "https://api.example.invalid"))

    monkeypatch.setattr(insights, "get_model", offline)
    r = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["latest"] is None and body["last_error"]["status"] == "error"
    assert "Couldn't reach the AI provider" in body["last_error"]["error"]
    with SessionLocal() as db:
        row = db.scalars(select(AuditLog).where(AuditLog.action == "ai_insights.run").order_by(AuditLog.id.desc())).first()
        assert "failed" in row.summary


def test_agent_that_never_publishes_is_an_error(client, ins_env, with_key, monkeypatch):
    from agents.testing import assistant_message

    _script(monkeypatch, [READ_ALL, [assistant_message("All fine.")]])
    body = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"]).json()
    assert "without publishing" in body["last_error"]["error"]


def test_one_run_at_a_time(client, ins_env, with_key):
    with SessionLocal() as db:
        db.add(InsightRun(brief_date=BRIEF, trigger="scheduled", status="running", model="m", headline="", error="", dropped=0))
        db.commit()
    r = client.post(f"{BASE}/refresh", headers=ins_env["in_mgr"])
    assert r.status_code == 409 and "already being prepared" in r.json()["detail"]
    assert client.get(BASE, headers=ins_env["in_mgr"]).json()["running"] is True
    # a run stuck for longer than the limit counts as interrupted and no longer blocks
    with SessionLocal() as db:
        db.execute(text("UPDATE ai_insight_runs SET started_at = now() - interval '1 hour'"))
        db.commit()
    run_id = insights.claim_run("manual", None, BRIEF)
    with SessionLocal() as db:
        statuses = {r.id: (r.status, r.error) for r in db.scalars(select(InsightRun))}
    assert statuses[run_id][0] == "running"
    assert ("error", "The run was interrupted.") in statuses.values()


# --------------------------------------------------------------------------- schedule and settings

def test_schedule(client, admin, ins_env, with_key, monkeypatch):
    s = client.get("/api/settings", headers=admin).json()
    assert s["insights_enabled"] is True and s["insights_time"] == "07:00"
    assert client.put("/api/settings", headers=admin, json={**s, "insights_time": "25:00"}).status_code == 422
    r = client.put("/api/settings", headers=admin, json={**s, "insights_time": "08:30"})
    assert r.status_code == 200 and r.json()["insights_time"] == "08:30"

    at = lambda h, m=0: datetime(2020, 3, 11, h, m, tzinfo=TZ)  # noqa: E731
    with SessionLocal() as db:
        assert insights.scheduled_due(db, at(8, 29)) is None
        assert insights.scheduled_due(db, at(8, 30)) == BRIEF

    # a failed scheduled run is retried 30 minutes later, at most 3 times a morning
    monkeypatch.setattr(insights, "get_model", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    import asyncio

    asyncio.run(insights.run_brief("scheduled", None, BRIEF))
    with SessionLocal() as db:
        db.execute(text("UPDATE ai_insight_runs SET started_at = :t"), {"t": at(8, 31)})
        db.commit()
        assert insights.scheduled_due(db, at(8, 45)) is None
        assert insights.scheduled_due(db, at(9, 5)) == BRIEF
        for _ in range(2):
            db.add(InsightRun(brief_date=BRIEF, trigger="scheduled", status="error", model="m", headline="",
                              error="x", dropped=0, started_at=at(8, 31)))
        db.commit()
        assert insights.scheduled_due(db, at(12)) is None

    # once today's brief exists (here a manual one), the schedule doesn't run again
    with SessionLocal() as db:
        db.execute(delete(InsightRun))
        db.add(InsightRun(brief_date=BRIEF, trigger="manual", status="ok", model="m", headline="", error="", dropped=0))
        db.commit()
        assert insights.scheduled_due(db, at(12)) is None
        assert insights.scheduled_due(db, datetime(2020, 3, 12, 9, 0, tzinfo=TZ)) == date(2020, 3, 12)

    # switched off in Settings: never due
    r = client.put("/api/settings", headers=admin, json={**s, "insights_enabled": False})
    assert r.status_code == 200
    with SessionLocal() as db:
        assert insights.scheduled_due(db, datetime(2020, 3, 12, 9, 0, tzinfo=TZ)) is None
    client.put("/api/settings", headers=admin, json=s)


def test_manager_has_the_permission_by_default(client, ins_env):
    me = client.get("/api/auth/me", headers=ins_env["in_mgr"]).json()
    assert "ai.insights" in me["permissions"]
    me = client.get("/api/auth/me", headers=ins_env["in_cash"]).json()
    assert "ai.insights" not in me["permissions"]
