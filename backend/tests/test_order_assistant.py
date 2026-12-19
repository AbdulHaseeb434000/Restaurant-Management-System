"""AI Order Assistant: fuzzy menu matching, tools, draft checks and the endpoint, with a scripted model (no key)."""

import json

import openai
import httpx
import pytest
from agents.testing import ScriptedModel, assistant_message, function_call
from agents.usage import Usage
from sqlalchemy import select

from app import order_assistant as oa
from app.analyst import read_only_session
from app.config import settings
from app.database import SessionLocal
from app.models import AuditLog
from tests.conftest import login

BASE = "/api/order-assistant"


# --------------------------------------------------------------------------- fixtures

@pytest.fixture(scope="module")
def oa_env(client, admin, setup_data):
    cat = client.post("/api/menu/categories", headers=admin, json={"name": "OA Desi"}).json()
    drinks = client.post("/api/menu/categories", headers=admin, json={"name": "OA Drinks"}).json()

    def group(name, options, mn=1, mx=1):
        r = client.post("/api/menu/modifier-groups", headers=admin,
                        json={"name": name, "min_select": mn, "max_select": mx, "options": options})
        assert r.status_code == 201, r.text
        return r.json()

    size = group("OA Karahi Size", [{"name": "Half", "price": 0, "is_default": True}, {"name": "Full", "price": 600}])
    spice = group("OA Spice", [{"name": "Mild"}, {"name": "Hot"}])  # required, no default
    extras = group("OA Extras", [{"name": "Extra Raita", "price": 50}, {"name": "Salad", "price": 80}], mn=0, mx=0)

    def item(name, price, category=cat, **kw):
        r = client.post("/api/menu/items", headers=admin, json={"category_id": category["id"], "name": name, "price": price, **kw})
        assert r.status_code == 201, r.text
        return r.json()

    karahi = item("Chicken Karahi", 700, modifier_group_ids=[size["id"], extras["id"]])
    naan = item("Naan", 40)
    coke = item("Coca Cola 1.5 Ltr", 250, category=drinks)
    biryani = item("Mutton Biryani", 450, is_available=False)
    platter = item("Family Platter", 3000, available_takeaway=False, available_delivery=False)
    tikka = item("Chicken Tikka", 500, modifier_group_ids=[spice["id"]])

    client.post("/api/customers", headers=admin,
                json={"name": "Ali Raza", "phone": "03001234567", "address": "House 12, Model Town", "email": "", "notes": ""})

    users = (("oa_cash", "cashier"), ("oa_waiter", "waiter"), ("oa_kitchen", "kitchen"), ("oa_store", "storekeeper"))
    for username, role in users:
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username, "password": "secret123", "role": role})
        assert r.status_code == 201, r.text
    opt = {o["name"]: o["id"] for g in (size, spice, extras) for o in g["options"]}
    return {
        "karahi": karahi, "naan": naan, "coke": coke, "biryani": biryani, "platter": platter, "tikka": tikka,
        "opt": opt, **{u: login(client, u, "secret123") for u, _ in users},
    }


@pytest.fixture
def with_key(monkeypatch):
    monkeypatch.setattr(settings, "openai_api_key", "sk-test-not-real")


def _script(monkeypatch, steps, usage=None):
    model = ScriptedModel(steps, default_usage=usage)
    monkeypatch.setattr(oa, "get_model", lambda: model)
    return model


def _tool_outputs(call) -> list:
    return [i["output"] for i in call.input if isinstance(i, dict) and i.get("type") == "function_call_output"]


def _last_audit():
    with SessionLocal() as db:
        return db.scalars(select(AuditLog).where(AuditLog.action == "ai.order_parse").order_by(AuditLog.id.desc())).first()


# --------------------------------------------------------------------------- matching

def test_normalize_and_tokens():
    assert oa.normalize("2 Karahi (HALF), 1 coke 1.5!") == "2 karahi half 1 coke 1.5"
    assert oa.tokens("do murgh karhai aur nan") == ["do", "chicken", "karahi", "naan"]
    assert oa.tokens("coke") == ["coca", "cola"]


@pytest.mark.parametrize("query,name,good", [
    ("karahi", "Chicken Karahi", True),
    ("karhai", "Chicken Karahi", True),
    ("murgh karahi", "Chicken Karahi", True),
    ("chiken karahi", "Chicken Karahi", True),
    ("nan", "Naan", True),
    ("coke 1.5", "Coca Cola 1.5 Ltr", True),
    ("biriyani", "Mutton Biryani", True),
    ("naan", "Chicken Karahi", False),
    ("pizza", "Chicken Karahi", False),
])
def test_match_score(query, name, good):
    s = oa.match_score(query, name)
    assert (s >= 0.45) is good, (query, name, s)


def test_match_prefers_the_closer_item():
    assert oa.match_score("chicken karahi", "Chicken Karahi") > oa.match_score("chicken karahi", "Chicken Tikka")
    assert oa.match_score("ck1", "Anything", code="CK1") == 1.0
    assert oa.match_score("naan", "Naan") > oa.match_score("naan", "Garlic Naan")
    assert oa.match_score("karahi half", "Chicken Karahi (Half)") > oa.match_score("karahi half", "Chicken Karahi (Full)")
    # a brand name finds the menu's generic soft drink, and the size picks the bottle
    assert oa.match_score("coke 1.5", "Soft Drink (1.5L)") > oa.match_score("coke 1.5", "Soft Drink (Regular)") >= 0.45
    assert oa.normalize("Soft Drink (1.5L)") == "soft drink 1.5 l"


# --------------------------------------------------------------------------- tools (read-only data)

def test_search_menu_data(oa_env):
    out = oa.search_menu_data("karhai")
    assert out["results"][0]["menu_item_id"] == oa_env["karahi"]["id"]
    first = out["results"][0]
    assert first["price"] == 700 and first["sold_out"] is False
    groups = {g["name"]: g for g in first["modifier_groups"]}
    assert [o["name"] for o in groups["OA Karahi Size"]["options"]] == ["Half", "Full"]
    assert groups["OA Karahi Size"]["choose"] == "exactly 1"

    coke = oa.search_menu_data("coke 1.5")["results"][0]
    assert coke["menu_item_id"] == oa_env["coke"]["id"]
    sold = oa.search_menu_data("biryani")["results"][0]
    assert sold["menu_item_id"] == oa_env["biryani"]["id"] and sold["sold_out"] is True
    platter = oa.search_menu_data("family platter")["results"][0]
    assert platter["sold_for"] == ["dine_in"]

    assert oa.search_menu_data("zzzz qqqq")["results"] == []
    assert "error" in oa.search_menu_data("  ")


def test_list_menu_and_find_customer(oa_env):
    menu = oa.list_menu_data()
    names = {r["name"]: r for r in menu["items"]}
    assert {"Chicken Karahi", "Naan", "Coca Cola 1.5 Ltr"} <= set(names)
    assert names["Mutton Biryani"]["sold_out"] is True
    assert names["Chicken Karahi"]["options"] == ["OA Karahi Size", "OA Extras"]

    assert oa.find_customer_data("0300 1234567") == {
        "found": True, "name": "Ali Raza", "phone": "03001234567", "address": "House 12, Model Town"}
    assert oa.find_customer_data("0399")["found"] is False
    assert oa.find_customer_data("")["found"] is False


# --------------------------------------------------------------------------- draft checks

def _check(draft: dict, hint=None) -> dict:
    with read_only_session() as db:
        return oa.check_draft(db, oa.OrderDraft.model_validate(draft), hint)


def test_check_draft_prices_and_options_come_from_the_menu(oa_env):
    opt = oa_env["opt"]
    out = _check({"order_type": "takeaway", "lines": [
        {"source_text": "2 karahi full", "menu_item_id": oa_env["karahi"]["id"], "quantity": 2,
         "option_ids": [opt["Full"], opt["Extra Raita"]], "notes": "less spicy"},
        {"source_text": "4 naan", "menu_item_id": oa_env["naan"]["id"], "quantity": 4},
    ]})
    k, n = out["lines"]
    assert k["unit_price"] == 1350 and k["option_ids"] == [opt["Full"], opt["Extra Raita"]]
    assert [m["option_name"] for m in k["modifiers"]] == ["Full", "Extra Raita"]
    assert k["notes"] == "less spicy" and k["unsure"] is False
    assert n["unit_price"] == 40 and n["quantity"] == 4
    assert out["unmatched"] == [] and out["order_type"] == "takeaway"


def test_check_draft_catches_bad_lines(oa_env):
    opt = oa_env["opt"]
    out = _check({"order_type": "delivery", "lines": [
        {"source_text": "pizza", "menu_item_id": 999999, "quantity": 1},
        {"source_text": "biryani", "menu_item_id": oa_env["biryani"]["id"], "quantity": 1},
        {"source_text": "platter", "menu_item_id": oa_env["platter"]["id"], "quantity": 1},
        {"source_text": "karahi", "menu_item_id": oa_env["karahi"]["id"], "quantity": 2, "option_ids": [opt["Hot"]]},
        {"source_text": "tikka", "menu_item_id": oa_env["tikka"]["id"], "quantity": 1},
        {"source_text": "500 naan", "menu_item_id": oa_env["naan"]["id"], "quantity": 500},
    ], "unmatched": [{"source_text": "1 sheesha", "reason": "not on the menu", "candidate_ids": [999999]}]})
    reasons = {u["source_text"]: u["reason"] for u in out["unmatched"]}
    assert reasons["1 sheesha"] == "not on the menu"
    assert reasons["pizza"] == "Not found on the menu"
    assert "sold out" in reasons["biryani"]
    assert "not sold for delivery" in reasons["platter"]
    assert reasons["tikka"].startswith("OA Spice not given (choose Mild, Hot)")  # required, no default
    sheesha = next(u for u in out["unmatched"] if u["source_text"] == "1 sheesha")
    assert sheesha["candidates"] == []  # unknown candidate ids are dropped

    karahi, naan = out["lines"]
    # wrong-group option dropped, missing size filled with the default, flagged for the cashier
    assert karahi["option_ids"] == [opt["Half"]] and karahi["unsure"] is True
    assert "doesn't belong" in karahi["unsure_reason"] and "used Half" in karahi["unsure_reason"]
    assert naan["quantity"] == oa.MAX_QTY and naan["unsure"] is True


def test_check_draft_order_type_and_customer(oa_env):
    out = _check({"customer_phone": "03001234567", "lines": [
        {"menu_item_id": oa_env["naan"]["id"], "quantity": 1}]}, hint="takeaway")
    assert out["order_type"] == "takeaway" and out["order_type_guessed"] is True
    assert out["customer_name"] == "Ali Raza" and out["known_customer"] is True
    assert out["delivery_address"] == ""  # saved address only fills a delivery order

    out = _check({"customer_phone": "03001234567", "order_type": "delivery", "lines": []})
    assert out["delivery_address"] == "House 12, Model Town"

    # adding to an existing dine-in order: the text's "deliver" doesn't change the type, and lines are
    # checked against dine-in
    with read_only_session() as db:
        fixed = oa.check_draft(db, oa.OrderDraft.model_validate({"order_type": "delivery", "lines": [
            {"menu_item_id": oa_env["platter"]["id"], "quantity": 1}]}), "dine_in", fixed_type=True)
    assert fixed["order_type"] == "dine_in" and fixed["lines"][0]["name"] == "Family Platter"

    out = _check({"delivery_address": "House 5, Gulberg", "lines": []}, hint="dine_in")
    assert out["order_type"] == "delivery" and out["order_type_guessed"] is False and out["known_customer"] is False


# --------------------------------------------------------------------------- endpoint access

def test_status_and_permissions(client, admin, oa_env, monkeypatch):
    for who in ("oa_cash", "oa_waiter"):
        assert client.get(f"{BASE}/status", headers=oa_env[who]).json() == {"configured": False, "model": settings.analyst_model}
    for who in ("oa_kitchen", "oa_store"):
        assert client.get(f"{BASE}/status", headers=oa_env[who]).status_code == 403
        assert client.post(f"{BASE}/read", headers=oa_env[who], json={"text": "2 naan"}).status_code == 403
    monkeypatch.setattr(settings, "openai_api_key", "sk-x")
    assert client.get(f"{BASE}/status", headers=admin).json()["configured"] is True


def test_read_without_key_is_503(client, oa_env):
    r = client.post(f"{BASE}/read", headers=oa_env["oa_cash"], json={"text": "2 naan"})
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]


def test_read_validates_input(client, oa_env, with_key):
    h = oa_env["oa_cash"]
    assert client.post(f"{BASE}/read", headers=h, json={"text": ""}).status_code == 422
    assert client.post(f"{BASE}/read", headers=h, json={"text": "   "}).status_code == 422
    assert client.post(f"{BASE}/read", headers=h, json={"text": "x" * (oa.MAX_TEXT + 1)}).status_code == 422
    assert client.post(f"{BASE}/read", headers=h, json={"text": "2 naan", "order_type": "drive_thru"}).status_code == 422


# --------------------------------------------------------------------------- end to end with a scripted model

TEXT = "2 karahi half, 4 naan, 1 coke 1.5, 1 sheesha. deliver House 12 Model Town 0300-1234567"


def test_read_end_to_end(client, oa_env, with_key, monkeypatch):
    opt = oa_env["opt"]
    draft = {
        "order_type": "delivery", "customer_phone": "0300-1234567", "delivery_address": "House 12 Model Town",
        "lines": [
            {"source_text": "2 karahi half", "menu_item_id": oa_env["karahi"]["id"], "quantity": 2, "option_ids": [opt["Half"]]},
            {"source_text": "4 naan", "menu_item_id": oa_env["naan"]["id"], "quantity": 4},
            {"source_text": "1 coke 1.5", "menu_item_id": oa_env["coke"]["id"], "quantity": 1},
        ],
        "unmatched": [{"source_text": "1 sheesha", "reason": "Not on the menu"}],
    }
    model = _script(monkeypatch, [
        [function_call("search_menu", {"query": "karahi"}, call_id="c1"),
         function_call("search_menu", {"query": "naan"}, call_id="c2"),
         function_call("search_menu", {"query": "coke"}, call_id="c3"),
         function_call("find_customer", {"phone": "0300-1234567"}, call_id="c4")],
        [function_call("submit_order_draft", {"draft": draft}, call_id="c5")],
    ], usage=Usage(requests=1, input_tokens=900, output_tokens=120, total_tokens=1020))

    r = client.post(f"{BASE}/read", headers=oa_env["oa_cash"], json={"text": TEXT, "order_type": "takeaway"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order_type"] == "delivery" and body["order_type_guessed"] is False
    assert body["customer_name"] == "Ali Raza" and body["known_customer"] is True
    assert body["customer_phone"] == "0300-1234567" and body["delivery_address"] == "House 12 Model Town"
    assert [(ln["name"], ln["quantity"], ln["unit_price"]) for ln in body["lines"]] == [
        ("Chicken Karahi", 2, 700), ("Naan", 4, 40), ("Coca Cola 1.5 Ltr", 1, 250)]
    assert body["lines"][0]["modifiers"] == [{"group_name": "OA Karahi Size", "option_name": "Half", "price": 0}]
    assert body["unmatched"] == [{"source_text": "1 sheesha", "reason": "Not on the menu", "candidates": []}]

    model.assert_complete()
    first = model.calls[0]
    assert {t.name for t in first.tools} == {"search_menu", "list_menu", "find_customer", "submit_order_draft"}
    assert "Test Resto" in first.system_instructions and "takeaway order open" in first.system_instructions
    assert TEXT in json.dumps([i.get("content") for i in first.input if isinstance(i, dict)])
    outs = [json.loads(o) for o in _tool_outputs(model.calls[1])]
    assert outs[0]["results"][0]["name"] == "Chicken Karahi"
    assert outs[3] == {"found": True, "name": "Ali Raza", "phone": "03001234567", "address": "House 12, Model Town"}

    row = _last_audit()
    assert row.source == "agent" and row.agent == "Order Assistant" and row.user_name == "oa_cash"
    after = json.loads(row.after)
    assert after["outcome"] == "ok" and after["lines"] == 3 and after["unmatched"] == 1 and after["unsure"] == 0
    assert after["input_tokens"] == 1800 and after["output_tokens"] == 240 and after["requests"] == 2
    assert "0300" not in row.after and "Model Town" not in row.after  # the pasted text is not stored
    assert row.summary.startswith("AI read a pasted order: 3 line(s)")

    # nothing was created: no order exists for this customer phone
    assert all(o["customer_phone"] != "0300-1234567"
               for o in client.get("/api/orders", headers=oa_env["oa_cash"], params={"limit": 200}).json())


def test_read_without_draft_is_502_and_logged(client, oa_env, with_key, monkeypatch):
    _script(monkeypatch, [[assistant_message("Sorry, that doesn't look like an order.")]])
    r = client.post(f"{BASE}/read", headers=oa_env["oa_waiter"], json={"text": "hello how are you"})
    assert r.status_code == 502 and "could not read" in r.json()["detail"]
    row = _last_audit()
    assert json.loads(row.after)["outcome"] == "no_draft" and row.user_name == "oa_waiter"


def test_provider_offline_is_a_readable_502(client, oa_env, with_key, monkeypatch):
    err = openai.APIConnectionError(request=httpx.Request("POST", "https://api.example.com/v1/chat/completions"))
    _script(monkeypatch, [err])
    r = client.post(f"{BASE}/read", headers=oa_env["oa_cash"], json={"text": "2 naan"})
    assert r.status_code == 502
    assert r.json()["detail"].startswith("Couldn't reach the AI provider")
    after = json.loads(_last_audit().after)
    assert after["outcome"] == "error" and after["error"] == "APIConnectionError"


def test_audit_action_is_labelled(client, admin):
    labels = {a["key"]: a["label"] for a in client.get("/api/audit/actions", headers=admin).json()}
    assert labels["ai.order_parse"] == "AI read a pasted order"


def test_draft_lines_go_through_the_normal_order_flow(client, oa_env, with_key, monkeypatch):
    """What the POS does with the result: the cashier confirms and the lines are posted as a normal order."""
    opt = oa_env["opt"]
    _script(monkeypatch, [[function_call("submit_order_draft", {"draft": {
        "order_type": "takeaway", "customer_name": "Sana", "customer_phone": "0311-7654321",
        "lines": [
            {"source_text": "1 karahi full extra raita", "menu_item_id": oa_env["karahi"]["id"], "quantity": 1,
             "option_ids": [opt["Full"], opt["Extra Raita"]], "notes": "less spicy"},
            {"source_text": "karahi", "menu_item_id": oa_env["karahi"]["id"], "quantity": 1},  # size filled with Half
            {"source_text": "2 naan", "menu_item_id": oa_env["naan"]["id"], "quantity": 2},
        ]}}, call_id="c1")]])
    r = client.post(f"{BASE}/read", headers=oa_env["oa_cash"], json={"text": "1 karahi full extra raita, karahi, 2 naan - Sana 0311-7654321 pickup"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["lines"][1]["unsure"] is True and res["lines"][1]["option_ids"] == [opt["Half"]]

    order = client.post("/api/orders", headers=oa_env["oa_cash"], json={
        "order_type": res["order_type"], "customer_name": res["customer_name"], "customer_phone": res["customer_phone"],
        "items": [{"menu_item_id": ln["menu_item_id"], "quantity": ln["quantity"], "notes": ln["notes"],
                   "modifier_option_ids": ln["option_ids"]} for ln in res["lines"]],
    })
    assert order.status_code == 201, order.text
    o = order.json()
    assert o["subtotal"] == sum(ln["unit_price"] * ln["quantity"] for ln in res["lines"]) == 1350 + 700 + 80
    assert [i["line_total"] for i in o["items"]] == [1350, 700, 80]
