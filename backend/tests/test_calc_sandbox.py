"""Ask AI's run_calculation tool: report rows go to the calculation sandbox, answers come back.

Uses the real sandbox code (../sandbox) through an in-process transport, so no Docker, network or
OpenAI key is needed. The scripted model stands in for OpenAI.
"""

import asyncio
import json
import os
import sys

import httpx
import pytest
from agents.testing import ScriptedModel, assistant_message, function_call

from app import analyst, sandbox_client
from app.config import settings

SANDBOX_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "sandbox")
sys.path.insert(0, os.path.abspath(SANDBOX_DIR))
sandbox_server = pytest.importorskip("server", reason="sandbox/server.py not found")
pytest.importorskip("pandas", reason="the calculation tests run the real sandbox, which needs pandas")


def _sandbox_transport(seen: list | None = None):
    """httpx transport that hands each request to the sandbox's own run_job()."""

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/run"
        job = json.loads(request.content)
        if seen is not None:
            seen.append({"job": job, "token": request.headers.get("X-Sandbox-Token")})
        return httpx.Response(200, json=sandbox_server.run_job(job))

    return httpx.MockTransport(handle)


@pytest.fixture
def sandbox_on(monkeypatch):
    seen: list = []
    monkeypatch.setattr(settings, "sandbox_url", "http://sandbox:8000")
    monkeypatch.setattr(settings, "sandbox_token", "tok-123")
    monkeypatch.setattr(sandbox_client, "transport", _sandbox_transport(seen))
    return seen


@pytest.fixture(scope="module")
def orders(client, admin, setup_data):
    """Two completed orders today so the reports have rows (other test files may add more)."""
    for item, qty in ((setup_data["burger"], 2), (setup_data["fries"], 3)):
        o = client.post("/api/orders", headers=admin, json={"order_type": "takeaway", "items": [{"menu_item_id": item["id"], "quantity": qty}]})
        assert o.status_code == 201, o.text
        o = o.json()
        r = client.post(f"/api/orders/{o['id']}/complete", headers=admin, json={"payments": [{"method": "cash", "amount": o["total"]}]})
        assert r.status_code == 200 and r.json()["status"] == "completed", r.text
    return setup_data


def _item_rows():
    """Every row of today's item-sales report, read the normal way, to check the sandbox against."""
    rows = analyst.load_report(_ctx(), "item-sales")["rows"]
    assert len(rows) >= 2
    return rows


def _ctx():
    return analyst.AnalystContext(user_id=0, role="manager")


def _t(name, key, date_from=None, date_to=None):
    return analyst.CalcTable(name=name, report_key=key, date_from=date_from, date_to=date_to)


def test_tool_is_off_without_sandbox_url(client):
    agent = analyst.build_agent("gpt-5-mini", "R", "Rs")
    assert "run_calculation" not in {t.name for t in agent.tools}
    assert "run_calculation" not in agent.instructions
    out = asyncio.run(analyst.run_calculation_data(_ctx(), "result = 1", [_t("s", "item-sales")]))
    assert "switched off" in out["error"]


def test_tool_is_offered_with_sandbox_url(client, sandbox_on):
    agent = analyst.build_agent("gpt-5-mini", "R", "Rs")
    assert "run_calculation" in {t.name for t in agent.tools}
    assert "run_calculation" in agent.instructions


def test_calculation_over_full_report_rows(client, orders, sandbox_on, monkeypatch):
    monkeypatch.setattr(analyst, "MAX_ROWS_TO_MODEL", 1)  # the model sees 1 row, the sandbox gets all of them
    ctx = _ctx()
    out = asyncio.run(analyst.run_calculation_data(
        ctx,
        "result = items.sort_values('item')[['item', 'qty', 'revenue']].reset_index(drop=True)",
        [_t("items", "item-sales")],
    ))
    assert "error" not in out, out
    rows = sorted(_item_rows(), key=lambda r: r["item"])
    res = out["result"]
    assert res["type"] == "table" and res["row_count"] == len(rows) and len(res["rows"]) == 1
    assert res["rows"][0] == {"item": rows[0]["item"], "qty": float(rows[0]["qty"]), "revenue": float(rows[0]["revenue"])}
    assert "first 1 of" in res["note"]
    assert out["inputs"][0]["report"] == "item-sales" and out["inputs"][0]["rows"] == len(rows)
    assert ctx.sources[0]["key"] == "item-sales"

    # what reached the sandbox: every row, column keys and types, no labels, and the token
    sent = sandbox_on[-1]
    assert sent["token"] == "tok-123"
    assert len(sent["job"]["tables"]["items"]["rows"]) == len(rows)
    assert {"key": "revenue", "type": "money"} in sent["job"]["tables"]["items"]["columns"]


def test_calculation_combines_two_reports(client, orders, sandbox_on):
    out = asyncio.run(analyst.run_calculation_data(
        _ctx(),
        "result = {'item_revenue': items['revenue'].sum(), 'days': len(daily)}",
        [_t("items", "item-sales"), _t("daily", "daily-sales")],
    ))
    revenue = round(sum(float(r["revenue"]) for r in _item_rows()), 6)
    assert out["result"] == {"type": "value", "value": {"item_revenue": revenue, "days": out["inputs"][1]["rows"]}}


@pytest.mark.parametrize("code, tables, expect", [
    ("result = 1", [], "at least one table"),
    ("result = 1", [_t("a", "item-sales")] * 6, "at most 5"),
    ("result = 1", [_t("bad name", "item-sales")], "unique Python name"),
    ("result = 1", [_t("a", "item-sales"), _t("a", "daily-sales")], "unique Python name"),
    ("result = 1", [_t("a", "no-such")], "Table a: Unknown report"),
    ("result = 1", [_t("a", "daily-sales", "2026-02-01", "2026-01-01")], "Table a:"),
    ("import os\nresult = 1", [_t("a", "item-sales")], "not allowed"),
    ("result = a['nope'].sum()", [_t("a", "item-sales")], "KeyError"),
])
def test_calculation_errors_go_back_to_the_model(client, orders, sandbox_on, code, tables, expect):
    out = asyncio.run(analyst.run_calculation_data(_ctx(), code, tables))
    assert expect in out["error"], out


def test_calculation_respects_report_permissions(client, orders, sandbox_on):
    cashier = analyst.AnalystContext(user_id=0, role="cashier")
    out = asyncio.run(analyst.run_calculation_data(cashier, "result = 1", [_t("p", "profit-loss")]))
    assert "not allowed" in out["error"]
    assert sandbox_on == []  # nothing was sent


def test_sandbox_down_or_slow_is_readable(client, orders, monkeypatch):
    monkeypatch.setattr(settings, "sandbox_url", "http://sandbox:8000")

    def down(request):
        raise httpx.ConnectError("refused", request=request)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    def busy(request):
        return httpx.Response(429, json={"ok": False, "error": "The sandbox is busy. Try again in a moment."})

    for handler, expect in ((down, "could not be reached"), (slow, "did not answer in time"), (busy, "busy")):
        monkeypatch.setattr(sandbox_client, "transport", httpx.MockTransport(handler))
        out = asyncio.run(analyst.run_calculation_data(_ctx(), "result = 1", [_t("a", "item-sales")]))
        assert expect in out["error"], out


def test_agent_uses_run_calculation_end_to_end(client, ba_env_calc, sandbox_on, monkeypatch):
    model = ScriptedModel([
        [function_call("run_calculation", {
            "code": "result = round(items['revenue'].sum() / items['qty'].sum(), 2)",
            "tables": [{"name": "items", "report_key": "item-sales", "date_from": None, "date_to": None}],
        }, call_id="c1")],
        [assistant_message("Average revenue per item sold was Rs 320.")],
    ])
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")
    monkeypatch.setattr(analyst, "get_model", lambda: model)
    r = client.post("/api/analyst/ask", headers=ba_env_calc, json={"question": "Average revenue per item sold this week?"})
    assert r.status_code == 200, r.text
    assert r.json()["sources"][0]["key"] == "item-sales"
    outputs = [json.loads(i["output"]) for i in model.calls[1].input if isinstance(i, dict) and i.get("type") == "function_call_output"]
    rows = _item_rows()
    expected = round(sum(float(r["revenue"]) for r in rows) / sum(float(r["qty"]) for r in rows), 2)
    assert outputs[-1]["result"] == {"type": "value", "value": expected}
    assert "run_calculation" in {t.name for t in model.calls[0].tools}
    model.assert_complete()


@pytest.fixture
def ba_env_calc(client, admin, orders):
    return admin
