"""Device manager: kitchen stations, devices, KDS pairing and station routing, network printing (with a
fake printer listening on localhost), online status, permissions and the audit log."""

import socket
import threading

import pytest

from app import devices as svc
from tests.conftest import login


class FakePrinter:
    """A raw-TCP 'printer' on localhost that keeps every job it receives."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.jobs: list[bytes] = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                chunks = []
                while chunk := conn.recv(65536):
                    chunks.append(chunk)
                if chunks:
                    self.jobs.append(b"".join(chunks))

    def close(self):
        self._stop = True
        self.sock.close()


def closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def dev(client, admin):
    users = {}
    for username, role in (("dv_mgr", "manager"), ("dv_cook", "kitchen"), ("dv_cash", "cashier")):
        r = client.post("/api/users", headers=admin, json={"username": username, "full_name": username.title(), "password": "secret123", "role": role})
        assert r.status_code in (200, 201), r.text
        users[username] = login(client, username, "secret123")
    cats = {}
    for name in ("DV Grill", "DV Drinks", "DV Desserts"):
        cats[name] = client.post("/api/menu/categories", headers=admin, json={"name": name}).json()["id"]
    items = {}
    for name, cat, price in (("DV Tikka", "DV Grill", 900), ("DV Lime", "DV Drinks", 250), ("DV Kheer", "DV Desserts", 300)):
        r = client.post("/api/menu/items", headers=admin, json={"category_id": cats[cat], "name": name, "price": price})
        items[name] = r.json()["id"]
    yield {**users, "cats": cats, "items": items}
    # leave no devices behind: other test modules send KOTs too
    for d in client.get("/api/devices", headers=admin).json():
        client.delete(f"/api/devices/{d['id']}", headers=admin)


def _audit(client, admin, **params):
    return client.get("/api/audit", headers=admin, params={"limit": 200, **params}).json()["items"]


def _station(client, h, name, cat_ids):
    r = client.post("/api/stations", headers=h, json={"name": name, "category_ids": cat_ids})
    assert r.status_code == 201, r.text
    return r.json()


def _order(client, h, items, send=True):
    r = client.post("/api/orders", headers=h, json={
        "order_type": "takeaway", "customer_name": "DV",
        "items": [{"menu_item_id": i, "quantity": 1} for i in items], "send_to_kitchen": send})
    assert r.status_code == 201, r.text
    return r.json()


# --------------------------------------------------------------------------- permissions and schema

def test_permissions(client, dev):
    assert client.get("/api/devices", headers=dev["dv_cash"]).status_code == 403
    assert client.get("/api/devices", headers=dev["dv_cook"]).status_code == 403
    assert client.get("/api/stations", headers=dev["dv_cook"]).status_code == 403
    assert client.get("/api/devices", headers=dev["dv_mgr"]).status_code == 200
    me = client.get("/api/auth/me", headers=dev["dv_mgr"]).json()
    assert "devices.manage" in me["permissions"]
    assert client.post("/api/devices/claim", headers=dev["dv_cash"], json={"code": "123456"}).status_code == 400  # kitchen.view: may try


def test_migration_matches_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.database import Base, engine
    from app import device_models  # noqa: F401

    ours = {"kitchen_stations", "station_categories", "devices", "device_stations"}
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    mine = [d for d in diffs if any(t in repr(d) for t in ours)]
    assert mine == []


# --------------------------------------------------------------------------- stations

def test_stations_route_categories_and_are_audited(client, admin, dev):
    m, cats = dev["dv_mgr"], dev["cats"]
    grill = _station(client, m, "DV Grill Station", [cats["DV Grill"], cats["DV Drinks"]])
    assert set(grill["category_names"]) == {"DV Grill", "DV Drinks"}
    assert client.post("/api/stations", headers=m, json={"name": "DV Grill Station"}).status_code == 409
    # a category belongs to one station: giving Drinks to the bar takes it off the grill
    bar = _station(client, m, "DV Bar", [cats["DV Drinks"]])
    stations = {s["name"]: s for s in client.get("/api/stations", headers=m).json()}
    assert stations["DV Grill Station"]["category_names"] == ["DV Grill"]
    assert stations["DV Bar"]["category_names"] == ["DV Drinks"]
    r = client.put(f"/api/stations/{bar['id']}", headers=m, json={"name": "DV Bar", "sort_order": 2, "category_ids": [cats["DV Drinks"]]})
    assert r.status_code == 200 and r.json()["sort_order"] == 2
    assert client.post("/api/stations", headers=m, json={"name": "X", "category_ids": [999999]}).status_code == 400

    temp = _station(client, m, "DV Temp", [])
    assert client.delete(f"/api/stations/{temp['id']}", headers=m).status_code == 204
    acts = {(e["action"], e["entity_id"]) for e in _audit(client, admin, entity_type="station")}
    assert ("station.create", str(grill["id"])) in acts and ("station.update", str(bar["id"])) in acts
    assert ("station.delete", str(temp["id"])) in acts
    upd = next(e for e in _audit(client, admin, action="station.update") if e["entity_id"] == str(bar["id"]))
    assert upd["after"] == {"sort_order": 2}


# --------------------------------------------------------------------------- devices

def test_device_validation_and_audit(client, admin, dev):
    m = dev["dv_mgr"]
    r = client.post("/api/devices", headers=m, json={"name": "No IP", "kind": "receipt_printer", "connection": "network"})
    assert r.status_code == 422 and "IP address" in r.text
    r = client.post("/api/devices", headers=m, json={"name": "Reader", "kind": "card_reader", "connection": "network", "host": "10.0.0.9"})
    assert r.status_code == 422 and "port" in r.text
    r = client.post("/api/devices", headers=m, json={"name": "Counter USB", "kind": "receipt_printer", "connection": "usb",
                                                      "host": "ignored", "paper_width": 58, "open_drawer": True})
    usb = r.json()
    assert r.status_code == 201 and usb["host"] == "" and usb["status"] == "not_monitored" and usb["open_drawer"]
    assert client.post(f"/api/devices/{usb['id']}/test", headers=m).status_code == 400
    # a KDS screen is always a browser; stations only matter for kitchen devices
    kds = client.post("/api/devices", headers=m, json={"name": "DV KDS", "kind": "kds_screen", "connection": "network", "host": "1.2.3.4"}).json()
    assert kds["connection"] == "browser" and kds["host"] == "" and kds["status"] == "not_paired"
    assert kds["connection_label"] == "Browser (paired screen)"
    r = client.put(f"/api/devices/{usb['id']}", headers=m, json={**{k: usb[k] for k in ("kind", "connection", "paper_width", "open_drawer")}, "name": "Counter USB 2"})
    assert r.status_code == 200 and r.json()["name"] == "Counter USB 2"
    assert client.post("/api/devices", headers=m, json={"name": "Bad", "kind": "kitchen_printer", "connection": "usb", "station_ids": [999999]}).status_code == 400
    assert client.delete(f"/api/devices/{usb['id']}", headers=m).status_code == 204
    acts = {e["action"] for e in _audit(client, admin, entity_type="device") if e["entity_id"] == str(usb["id"])}
    assert {"device.create", "device.update", "device.delete"} <= acts
    client.delete(f"/api/devices/{kds['id']}", headers=m)


def test_pairing_a_kds_screen(client, admin, dev):
    m, cook = dev["dv_mgr"], dev["dv_cook"]
    kds = client.post("/api/devices", headers=m, json={"name": "DV Pair KDS", "kind": "kds_screen"}).json()
    assert client.post("/api/devices/claim", headers=cook, json={"code": "000000"}).status_code == 400
    pair = client.post(f"/api/devices/{kds['id']}/pair", headers=m).json()
    assert len(pair["code"]) == 6 and pair["device"]["pairing_code"] == pair["code"]
    assert client.post(f"/api/devices/{kds['id']}/pair", headers=dev["dv_cook"]).status_code == 403

    r = client.post("/api/devices/claim", headers=cook, json={"code": pair["code"]})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    assert r.json()["device"]["name"] == "DV Pair KDS"
    assert client.post("/api/devices/claim", headers=cook, json={"code": pair["code"]}).status_code == 400  # one use

    screen = {**cook, "X-Device-Token": token}
    assert client.get("/api/devices/this", headers=screen).json()["id"] == kds["id"]
    assert client.get("/api/devices/this", headers={**cook, "X-Device-Token": "nope"}).status_code == 404
    listed = next(d for d in client.get("/api/devices", headers=m).json() if d["id"] == kds["id"])
    assert listed["paired"] and listed["status"] == "online" and listed["pairing_code"] is None

    assert client.post(f"/api/devices/{kds['id']}/unpair", headers=m).json()["status"] == "not_paired"
    assert client.get("/api/devices/this", headers=screen).status_code == 404
    acts = [e["action"] for e in _audit(client, admin, entity_type="device") if e["entity_id"] == str(kds["id"])]
    assert "device.pair" in acts and "device.unpair" in acts
    pair_row = next(e for e in _audit(client, admin, action="device.pair") if e["entity_id"] == str(kds["id"]))
    assert pair_row["user_name"] == "Dv_Cook"
    client.delete(f"/api/devices/{kds['id']}", headers=m)


def test_kds_screen_shows_only_its_stations(client, admin, dev):
    m, cook, items = dev["dv_mgr"], dev["dv_cook"], dev["items"]
    stations = {s["name"]: s["id"] for s in client.get("/api/stations", headers=m).json()}
    kds = client.post("/api/devices", headers=m, json={"name": "DV Bar KDS", "kind": "kds_screen", "station_ids": [stations["DV Bar"]]}).json()
    token = client.post("/api/devices/claim", headers=cook, json={"code": client.post(f"/api/devices/{kds['id']}/pair", headers=m).json()["code"]}).json()["token"]
    screen = {**cook, "X-Device-Token": token}

    order = _order(client, m, [items["DV Tikka"], items["DV Lime"], items["DV Kheer"]])

    def names(h):
        t = [t for t in client.get("/api/kitchen/tickets", headers=h).json() if t["order_id"] == order["id"]]
        return sorted(i["name"] for x in t for i in x["items"])

    assert names(cook) == ["DV Kheer", "DV Lime", "DV Tikka"]  # unpaired screens show everything
    assert names(screen) == ["DV Kheer", "DV Lime"]  # bar items + desserts (no station: goes everywhere)

    # "Ready" on the bar screen moves only the bar screen's items
    r = client.patch(f"/api/kitchen/tickets/{order['id']}/1", headers=screen, json={"status": "ready"})
    assert r.status_code == 200 and sorted(i["name"] for i in r.json()) == ["DV Kheer", "DV Lime"]
    status = {i["name"]: i["status"] for i in client.get(f"/api/orders/{order['id']}", headers=m).json()["items"]}
    assert status == {"DV Tikka": "sent", "DV Lime": "ready", "DV Kheer": "ready"}
    client.post(f"/api/orders/{order['id']}/cancel", headers=admin, json={"reason": "test cleanup"})
    client.delete(f"/api/devices/{kds['id']}", headers=m)


# --------------------------------------------------------------------------- network printers

def test_network_printer_test_page_status_and_kot_routing(client, admin, dev, monkeypatch):
    monkeypatch.setattr(svc, "PRINT_INLINE", True)
    m, items = dev["dv_mgr"], dev["items"]
    stations = {s["name"]: s["id"] for s in client.get("/api/stations", headers=m).json()}
    grill_printer, bar_printer = FakePrinter(), FakePrinter()
    try:
        grill = client.post("/api/devices", headers=m, json={
            "name": "DV Grill Printer", "kind": "kitchen_printer", "connection": "network", "host": "127.0.0.1",
            "port": grill_printer.port, "paper_width": 58, "station_ids": [stations["DV Grill Station"]]}).json()
        bar = client.post("/api/devices", headers=m, json={
            "name": "DV Bar Printer", "kind": "kitchen_printer", "connection": "network", "host": "127.0.0.1",
            "port": bar_printer.port, "copies": 2, "station_ids": [stations["DV Bar"]]}).json()
        assert grill["status"] == "unknown" and grill["effective_port"] == grill_printer.port

        # test page
        r = client.post(f"/api/devices/{grill['id']}/test", headers=m).json()
        assert r["ok"] and r["device"]["status"] == "online"
        assert b"TEST PRINT" in grill_printer.jobs[-1] and b"DV Grill Printer" in grill_printer.jobs[-1]

        # a KOT is split by station: each printer gets its own items (+ items with no station)
        order = _order(client, m, [items["DV Tikka"], items["DV Lime"], items["DV Kheer"]])
        grill_kot, bar_kots = grill_printer.jobs[-1], bar_printer.jobs[-2:]
        assert b"KOT #1" in grill_kot and b"DV Tikka" in grill_kot and b"DV Kheer" in grill_kot and b"DV Lime" not in grill_kot
        assert b"DV GRILL STATION" in grill_kot
        assert len(bar_printer.jobs) == 2 and bar_kots[0] == bar_kots[1]  # two copies
        assert b"DV Lime" in bar_kots[0] and b"DV Tikka" not in bar_kots[0]
        assert grill_kot.endswith(svc.CUT)

        # adding only a grill item later: KOT #2 goes to the grill printer only
        r = client.post(f"/api/orders/{order['id']}/items", headers=m, json={"items": [{"menu_item_id": items["DV Tikka"], "quantity": 2, "notes": "well done"}], "send_to_kitchen": True})
        assert r.status_code == 200
        assert b"KOT #2" in grill_printer.jobs[-1] and b"2 x DV Tikka" in grill_printer.jobs[-1] and b"well done" in grill_printer.jobs[-1]
        assert len(bar_printer.jobs) == 2

        # printer switched off: the order still goes through, the device shows offline with the error
        bar_printer.close()
        client.put(f"/api/devices/{bar['id']}", headers=m, json={**{k: bar[k] for k in ("name", "kind", "connection", "host", "copies", "station_ids")}, "port": closed_port()})
        order2 = _order(client, m, [items["DV Lime"]])
        assert order2["items"][0]["status"] == "sent"
        listed = {d["id"]: d for d in client.post("/api/devices/check", headers=m).json()}
        assert listed[bar["id"]]["status"] == "offline" and "Can't reach" in listed[bar["id"]]["last_error"]
        assert listed[grill["id"]]["status"] == "online"

        for o in (order, order2):
            client.post(f"/api/orders/{o['id']}/cancel", headers=admin, json={"reason": "test cleanup"})
    finally:
        grill_printer.close()
        bar_printer.close()


def test_status_rules():
    from datetime import timedelta

    from app.device_models import Device

    t = svc.now()
    d = Device(kind="kds_screen", connection="browser", host="", is_active=True, token_hash="x", last_seen_at=t - timedelta(seconds=30))
    assert svc.status_of(d, t) == "online"
    d.last_seen_at = t - timedelta(minutes=5)
    assert svc.status_of(d, t) == "offline"
    d.is_active = False
    assert svc.status_of(d, t) == "disabled"
    p = Device(kind="card_reader", connection="network", host="10.0.0.5", port=8080, is_active=True,
               last_checked_at=t - timedelta(minutes=30), last_status="ok")
    assert svc.status_of(p, t) == "unknown"  # an old check proves nothing
    assert svc.routes_to([], 5) and svc.routes_to([1], None) and not svc.routes_to([1], 2)
    assert svc.columns(58) == 32 and svc.columns(80) == 48
