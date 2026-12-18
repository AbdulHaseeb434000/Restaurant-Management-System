from datetime import date

TODAY = date.today().isoformat()
SETTINGS = {"restaurant_name": "Test Resto", "currency": "Rs", "tax_rate": 10, "service_charge_rate": 5,
            "default_delivery_fee": 100, "address": "", "phone": "", "receipt_footer": ""}


def _set_mode(client, admin, mode):
    r = client.put("/api/settings", headers=admin, json={**SETTINGS, "inventory_mode": mode, "recipe_stock_location": "kitchen"})
    assert r.status_code == 200, r.text


def _menu(client, admin, tag):
    cat = client.post("/api/menu/categories", headers=admin, json={"name": f"Modifier Cat {tag}"}).json()
    burger = client.post("/api/menu/items", headers=admin,
                         json={"category_id": cat["id"], "name": f"Mod Burger {tag}", "price": 500}).json()
    plain = client.post("/api/menu/items", headers=admin,
                        json={"category_id": cat["id"], "name": f"Mod Plain {tag}", "price": 100}).json()
    return cat, burger, plain


def _group(client, admin, **kw):
    body = {"name": "G", "min_select": 0, "max_select": 1, "options": [], **kw}
    return client.post("/api/menu/modifier-groups", headers=admin, json=body)


def _order(client, admin, items, **kw):
    return client.post("/api/orders", headers=admin, json={"order_type": "takeaway", "items": items, **kw})


def _opt(group, name):
    return next(o["id"] for o in group["options"] if o["name"] == name)


def test_modifier_group_editor(client, admin, setup_data):
    # rules are checked before saving
    assert _group(client, admin, name="Bad1", min_select=2, max_select=1,
                  options=[{"name": "A"}, {"name": "B"}]).status_code == 400
    assert _group(client, admin, name="Bad2", options=[{"name": "A"}, {"name": "a"}]).status_code == 400
    assert _group(client, admin, name="Bad3", min_select=2, max_select=2,
                  options=[{"name": "A"}, {"name": "B", "is_available": False}]).status_code == 400
    assert _group(client, admin, name="Bad4", options=[{"name": "A", "stock_qty": 1}]).status_code == 400
    assert _group(client, admin, name="Bad5", max_select=1,
                  options=[{"name": "A", "is_default": True}, {"name": "B", "is_default": True}]).status_code == 400

    r = _group(client, admin, name="Editor Size", min_select=1, max_select=1,
               options=[{"name": "Small", "price": 0}, {"name": "Large", "price": 150}])
    assert r.status_code == 201, r.text
    g = r.json()
    assert [o["name"] for o in g["options"]] == ["Small", "Large"] and g["options"][1]["price"] == 150
    assert _group(client, admin, name="Editor Size").status_code == 409

    # edit: keep Large (same id, new price), drop Small, add Medium
    large_id = _opt(g, "Large")
    r = client.put(f"/api/menu/modifier-groups/{g['id']}", headers=admin, json={
        "name": "Editor Size", "min_select": 1, "max_select": 1,
        "options": [{"name": "Medium", "price": 80}, {"id": large_id, "name": "Large", "price": 180}]})
    assert r.status_code == 200, r.text
    g2 = r.json()
    assert [(o["name"], o["price"]) for o in g2["options"]] == [("Medium", 80), ("Large", 180)]
    assert _opt(g2, "Large") == large_id
    # an option id from another group is refused
    other = _group(client, admin, name="Editor Other", options=[{"name": "X"}]).json()
    assert client.put(f"/api/menu/modifier-groups/{g['id']}", headers=admin, json={
        "name": "Editor Size", "options": [{"id": other["options"][0]["id"], "name": "X"}]}).status_code == 400

    # inactive groups are hidden unless asked for
    client.put(f"/api/menu/modifier-groups/{other['id']}", headers=admin,
               json={"name": "Editor Other", "is_active": False, "options": [{"name": "X"}]})
    names = {x["name"] for x in client.get("/api/menu/modifier-groups", headers=admin).json()}
    assert "Editor Other" not in names and "Editor Size" in names
    all_names = {x["name"] for x in client.get("/api/menu/modifier-groups", headers=admin,
                                               params={"include_inactive": True}).json()}
    assert "Editor Other" in all_names
    assert client.delete(f"/api/menu/modifier-groups/{other['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/menu/modifier-groups/{other['id']}", headers=admin).status_code == 404


def test_attach_groups_to_items(client, admin, setup_data):
    cat, burger, plain = _menu(client, admin, "A")
    assert burger["modifier_group_ids"] == []
    a = _group(client, admin, name="Attach A", options=[{"name": "x"}]).json()
    b = _group(client, admin, name="Attach B", options=[{"name": "y"}]).json()
    body = {k: burger[k] for k in ("category_id", "name", "price")}
    r = client.put(f"/api/menu/items/{burger['id']}", headers=admin, json={**body, "modifier_group_ids": [b["id"], a["id"]]})
    assert r.status_code == 200 and r.json()["modifier_group_ids"] == [b["id"], a["id"]]
    # saving the item without the field leaves its groups alone (e.g. the pricing agent's price change)
    r = client.put(f"/api/menu/items/{burger['id']}", headers=admin, json={**body, "price": 520})
    assert r.json()["modifier_group_ids"] == [b["id"], a["id"]]
    listed = {m["id"]: m for m in client.get("/api/menu/items", headers=admin).json()}
    assert listed[burger["id"]]["modifier_group_ids"] == [b["id"], a["id"]]
    assert listed[plain["id"]]["modifier_group_ids"] == []
    counts = {g["id"]: g["item_count"] for g in client.get("/api/menu/modifier-groups", headers=admin).json()}
    assert counts[a["id"]] == 1
    assert client.put(f"/api/menu/items/{burger['id']}", headers=admin,
                      json={**body, "modifier_group_ids": [999999]}).status_code == 400
    # create with groups in one call
    r = client.post("/api/menu/items", headers=admin, json={"category_id": cat["id"], "name": "Attach New", "price": 10,
                                                            "modifier_group_ids": [a["id"]]})
    assert r.status_code == 201 and r.json()["modifier_group_ids"] == [a["id"]]


def test_orders_with_modifiers(client, admin, setup_data):
    cat, burger, plain = _menu(client, admin, "O")
    size = _group(client, admin, name="Order Size", min_select=1, max_select=1,
                  options=[{"name": "Regular"}, {"name": "Large", "price": 100}]).json()
    addons = _group(client, admin, name="Order Add-ons", min_select=0, max_select=2,
                    options=[{"name": "Cheese", "price": 50}, {"name": "Egg", "price": 40},
                             {"name": "Bacon", "price": 90}, {"name": "Gold", "price": 999, "is_available": False}]).json()
    body = {k: burger[k] for k in ("category_id", "name", "price")}
    client.put(f"/api/menu/items/{burger['id']}", headers=admin,
               json={**body, "modifier_group_ids": [size["id"], addons["id"]]})
    large, regular = _opt(size, "Large"), _opt(size, "Regular")
    cheese, egg, bacon, gold = (_opt(addons, n) for n in ("Cheese", "Egg", "Bacon", "Gold"))

    # rule checks
    def err(mods, item=burger):
        r = _order(client, admin, [{"menu_item_id": item["id"], "quantity": 1, "modifier_option_ids": mods}])
        assert r.status_code == 400, r.text
        return r.json()["detail"]

    assert "Order Size" in err([])  # size is required
    assert "Order Size" in err([large, regular])  # only one size
    assert "Order Add-ons" in err([large, cheese, egg, bacon])  # at most 2 add-ons
    assert "unavailable" in err([large, gold])
    assert "twice" in err([large, large])
    assert "not offered" in err([large], item=plain)  # plain has no groups

    # items without modifiers still sell exactly as before
    r = _order(client, admin, [{"menu_item_id": plain["id"], "quantity": 2}])
    assert r.status_code == 201 and r.json()["subtotal"] == 200 and r.json()["items"][0]["modifiers"] == []

    # large + cheese + egg = 500 + 100 + 50 + 40 = 690 per burger
    r = _order(client, admin, [
        {"menu_item_id": burger["id"], "quantity": 2, "modifier_option_ids": [egg, cheese, large], "notes": "no onion"},
        {"menu_item_id": burger["id"], "quantity": 1, "modifier_option_ids": [regular]},
    ])
    assert r.status_code == 201, r.text
    o = r.json()
    big = next(i for i in o["items"] if i["modifier_total"] == 190)
    assert big["unit_price"] == 690 and big["line_total"] == 1380 and big["notes"] == "no onion"
    # shown size first, then add-ons in their order
    assert [(m["group_name"], m["option_name"], m["price"]) for m in big["modifiers"]] == [
        ("Order Size", "Large", 100), ("Order Add-ons", "Cheese", 50), ("Order Add-ons", "Egg", 40)]
    assert o["subtotal"] == 1380 + 500

    # the same choices merge into one line; different choices get their own line
    o = client.post(f"/api/orders/{o['id']}/items", headers=admin, json={"items": [
        {"menu_item_id": burger["id"], "quantity": 1, "modifier_option_ids": [large, cheese, egg], "notes": "no onion"},
        {"menu_item_id": burger["id"], "quantity": 1, "modifier_option_ids": [large, cheese]},
    ]}).json()
    assert len(o["items"]) == 3
    assert next(i for i in o["items"] if i["modifier_total"] == 190)["quantity"] == 3

    # kitchen ticket shows the modifiers
    o = client.post(f"/api/orders/{o['id']}/send-to-kitchen", headers=admin).json()
    tickets = [t for t in client.get("/api/kitchen/tickets", headers=admin).json() if t["order_id"] == o["id"]]
    kot_mods = {m["option_name"] for t in tickets for i in t["items"] for m in i["modifiers"]}
    assert {"Large", "Cheese", "Egg", "Regular"} <= kot_mods

    # a partial void keeps the modifiers on both parts
    big = next(i for i in o["items"] if i["modifier_total"] == 190)
    o = client.post(f"/api/orders/{o['id']}/items/{big['id']}/void", headers=admin,
                    json={"reason": "Wrong item punched", "quantity": 1}).json()
    voided = next(i for i in o["items"] if i["status"] == "cancelled")
    assert voided["unit_price"] == 690 and len(voided["modifiers"]) == 3
    # 2 x 690 + 500 + 650 = 2530
    assert o["subtotal"] == 2530

    # a later price change does not touch this order
    client.put(f"/api/menu/modifier-groups/{addons['id']}", headers=admin, json={
        "name": "Order Add-ons", "min_select": 0, "max_select": 2,
        "options": [{"id": cheese, "name": "Cheese", "price": 75}, {"id": egg, "name": "Egg", "price": 40}]})
    again = client.get(f"/api/orders/{o['id']}", headers=admin).json()
    assert again["subtotal"] == 2530

    done = client.post(f"/api/orders/{o['id']}/complete", headers=admin,
                       json={"payments": [{"method": "cash", "amount": o["total"]}]})
    assert done.status_code == 200, done.text

    rep = client.get("/api/reports/modifier-sales", headers=admin, params={"date_from": TODAY, "date_to": TODAY}).json()
    rows = {(r["group"], r["option"]): r for r in rep["rows"]}
    assert rows[("Order Size", "Large")]["qty"] == 3 and rows[("Order Size", "Large")]["revenue"] == 300
    assert rows[("Order Add-ons", "Cheese")]["qty"] == 3 and rows[("Order Add-ons", "Cheese")]["revenue"] == 150
    assert rows[("Order Add-ons", "Egg")]["qty"] == 2
    items = {r["item"]: r for r in client.get("/api/reports/item-sales", headers=admin,
                                              params={"date_from": TODAY, "date_to": TODAY}).json()["rows"]}
    assert items["Mod Burger O"]["revenue"] == 2530 and items["Mod Burger O"]["modifier_revenue"] == 2 * 190 + 150

    # deleting the group keeps the order's own copy of the choices
    assert client.delete(f"/api/menu/modifier-groups/{addons['id']}", headers=admin).status_code == 204
    kept = client.get(f"/api/orders/{o['id']}", headers=admin).json()
    names = {m["option_name"] for i in kept["items"] for m in i["modifiers"]}
    assert {"Cheese", "Egg"} <= names
    assert client.get("/api/menu/items", headers=admin).json() and \
        next(m for m in client.get("/api/menu/items", headers=admin).json() if m["id"] == burger["id"])["modifier_group_ids"] == [size["id"]]


def test_addon_ingredients_in_recipe_mode(client, admin, setup_data):
    unit = client.post("/api/inventory/units", headers=admin, json={"name": "Slice-m", "abbreviation": "slm"}).json()
    sup = client.post("/api/inventory/suppliers", headers=admin, json={"name": "Modifier Supplier"}).json()
    cheese = client.post("/api/inventory/items", headers=admin, json={"name": "Mod Cheese", "unit_id": unit["id"]}).json()
    bun = client.post("/api/inventory/items", headers=admin, json={"name": "Mod Bun", "unit_id": unit["id"]}).json()
    client.post("/api/inventory/purchases", headers=admin, json={
        "supplier_id": sup["id"], "purchase_date": TODAY,
        "items": [{"item_id": cheese["id"], "quantity": 20, "unit_cost": 10},
                  {"item_id": bun["id"], "quantity": 20, "unit_cost": 20}]})
    client.post("/api/inventory/issues", headers=admin, json={"issue_date": TODAY, "items": [
        {"item_id": cheese["id"], "quantity": 10}, {"item_id": bun["id"], "quantity": 10}]})
    cat = client.post("/api/menu/categories", headers=admin, json={"name": "Mod Recipe Cat"}).json()
    dish = client.post("/api/menu/items", headers=admin,
                       json={"category_id": cat["id"], "name": "Mod Cheeseburger", "price": 300}).json()
    client.put(f"/api/menu/items/{dish['id']}/recipe", headers=admin,
               json={"lines": [{"inventory_item_id": bun["id"], "quantity": 1}]})
    g = _group(client, admin, name="Recipe Add-ons", min_select=0, max_select=0, options=[
        {"name": "Extra Cheese", "price": 60, "inventory_item_id": cheese["id"], "stock_qty": 2},
        {"name": "No Sauce", "price": 0}]).json()
    assert g["options"][0]["inventory_item_name"] == "Mod Cheese"
    body = {k: dish[k] for k in ("category_id", "name", "price")}
    client.put(f"/api/menu/items/{dish['id']}", headers=admin, json={**body, "modifier_group_ids": [g["id"]]})

    _set_mode(client, admin, "recipe")
    try:
        o = _order(client, admin, [
            {"menu_item_id": dish["id"], "quantity": 3, "modifier_option_ids": [_opt(g, "Extra Cheese"), _opt(g, "No Sauce")]},
            {"menu_item_id": dish["id"], "quantity": 1},
        ]).json()
        o = client.post(f"/api/orders/{o['id']}/complete", headers=admin,
                        json={"payments": [{"method": "cash", "amount": o["total"]}]}).json()
        assert o["status"] == "completed"
        inv = lambda iid: client.get(f"/api/inventory/items/{iid}", headers=admin).json()  # noqa: E731
        assert inv(cheese["id"])["kitchen_qty"] == 10 - 6  # 3 burgers x 2 slices
        assert inv(bun["id"])["kitchen_qty"] == 10 - 4

        var = client.get("/api/reports/ingredient-variance", headers=admin,
                         params={"date_from": TODAY, "date_to": TODAY}).json()["rows"]
        assert next(r for r in var if r["item"] == "Mod Cheese")["expected"] == 6

        # profit & loss still runs with add-on costs in the lines
        pl = client.get("/api/reports/profit-loss", headers=admin, params={"date_from": TODAY, "date_to": TODAY})
        assert pl.status_code == 200

        # reopening puts the add-on stock back too
        client.post(f"/api/orders/{o['id']}/reopen", headers=admin)
        assert inv(cheese["id"])["kitchen_qty"] == 10
    finally:
        _set_mode(client, admin, "issue")


def test_modifier_groups_need_menu_permission_and_are_audited(client, admin, setup_data):
    from tests.conftest import login

    r = client.post("/api/users", headers=admin, json={"username": "mg_cash", "full_name": "MG Cash",
                                                       "password": "secret123", "role": "cashier"})
    assert r.status_code == 201, r.text
    cash = login(client, "mg_cash", "secret123")
    assert _group(client, cash, name="NoPerm").status_code == 403

    g = _group(client, admin, name="Audited Sauce", options=[{"name": "Mayo", "price": 20}]).json()
    body = {"name": "Audited Sauce", "min_select": 0, "max_select": 1,
            "options": [{"id": g["options"][0]["id"], "name": "Mayo", "price": 35}]}
    assert client.put(f"/api/menu/modifier-groups/{g['id']}", headers=admin, json=body).status_code == 200
    assert client.delete(f"/api/menu/modifier-groups/{g['id']}", headers=admin).status_code == 204

    rows = client.get("/api/audit", headers=admin, params={"entity_type": "modifier_group"}).json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    mine = [x for x in rows if x["entity_id"] == str(g["id"])]
    assert {x["action"] for x in mine} == {"modifier_group.create", "modifier_group.update", "modifier_group.delete"}
    upd = next(x for x in mine if x["action"] == "modifier_group.update")
    assert upd["after"]["options"]["Mayo"] == 35 and upd["before"]["options"]["Mayo"] == 20
