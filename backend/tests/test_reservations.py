"""Reservations, the waitlist, seating (opens a dine-in order) and the floor plan's booking info."""

from datetime import datetime, timedelta

import pytest

from app.utils import TZ
from tests.conftest import login

FUTURE = (datetime.now(TZ) + timedelta(days=30)).date().isoformat()


@pytest.fixture(scope="module")
def floor(client, admin, setup_data):
    area = client.post("/api/areas", headers=admin, json={"name": "Patio"}).json()
    made = {}
    for name, cap in (("P4", 4), ("P2", 2), ("P6", 6), ("P3", 3), ("P10", 10)):
        r = client.post("/api/tables", headers=admin, json={"name": name, "area_id": area["id"], "capacity": cap})
        assert r.status_code == 201, r.text
        made[name] = r.json()["id"]
    return made


def book(client, h, **kw):
    body = {"guest_name": "Ali", "guest_phone": "", "party_size": 4, "date": FUTURE, "time": "19:00",
            "duration_minutes": 90, "table_id": None, "special_requests": ""}
    body.update(kw)
    return client.post("/api/reservations", headers=h, json=body)


def now_hm():
    return datetime.now(TZ).strftime("%H:%M"), datetime.now(TZ).date().isoformat()


def test_book_and_no_double_booking(client, admin, floor):
    r = book(client, admin, table_id=floor["P4"], guest_phone="0300-1111111", special_requests="Birthday")
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["reservation_no"].startswith("RSV-")
    assert first["status"] == "booked" and first["table_name"] == "P4"
    assert first["customer_id"]  # phone links / creates a customer

    # overlapping time on the same table is refused
    r = book(client, admin, table_id=floor["P4"], time="20:00", guest_name="Sara")
    assert r.status_code == 409 and "already booked" in r.json()["detail"]
    # back to back (starts when the first ends) is fine
    assert book(client, admin, table_id=floor["P4"], time="20:30", guest_name="Sara").status_code == 201
    # party bigger than the table is refused
    r = book(client, admin, table_id=floor["P2"], party_size=5)
    assert r.status_code == 400 and "seats 2" in r.json()["detail"]
    # a booking for a party size only, no table yet
    r = book(client, admin, party_size=8, guest_name="Office party")
    assert r.status_code == 201 and r.json()["table_id"] is None

    listed = client.get("/api/reservations", headers=admin, params={"date": FUTURE}).json()
    assert [x["guest_name"] for x in listed][:1] == ["Ali"]
    assert len(listed) == 3

    avail = {a["name"]: a for a in client.get("/api/reservations/availability", headers=admin, params={
        "date": FUTURE, "time": "19:30", "party_size": 4, "duration_minutes": 60}).json()}
    assert avail["P4"]["free"] is False and "Ali" in avail["P4"]["conflict"]
    assert avail["P2"]["fits"] is False
    assert avail["P6"]["fits"] and avail["P6"]["free"]


def test_past_time_is_refused(client, admin, floor):
    yesterday = (datetime.now(TZ) - timedelta(days=1)).date().isoformat()
    r = book(client, admin, date=yesterday)
    assert r.status_code == 400 and "passed" in r.json()["detail"]


def test_edit_cancel_restore_and_no_show(client, admin, floor):
    res = book(client, admin, table_id=floor["P6"], time="12:00", guest_name="Bilal", party_size=5).json()
    other = book(client, admin, table_id=floor["P6"], time="14:00", guest_name="Hina").json()
    base = {"guest_name": "Bilal", "guest_phone": "", "party_size": 5, "date": FUTURE, "duration_minutes": 90,
            "table_id": floor["P6"], "special_requests": "Window seat"}

    # moving into Hina's slot clashes; editing in place (same table, same time) does not clash with itself
    r = client.put(f"/api/reservations/{res['id']}", headers=admin, json={**base, "time": "13:00"})
    assert r.status_code == 409
    r = client.put(f"/api/reservations/{res['id']}", headers=admin, json={**base, "time": "12:00"})
    assert r.status_code == 200 and r.json()["special_requests"] == "Window seat"

    r = client.post(f"/api/reservations/{res['id']}/cancel", headers=admin, json={"reason": "Changed plans"})
    assert r.json()["status"] == "cancelled" and r.json()["cancel_reason"] == "Changed plans"
    assert client.put(f"/api/reservations/{res['id']}", headers=admin, json={**base, "time": "12:00"}).status_code == 400
    # the freed slot can be booked by someone else, and then the cancelled one can't come back
    taken = book(client, admin, table_id=floor["P6"], time="12:30", guest_name="Usman").json()
    r = client.post(f"/api/reservations/{res['id']}/restore", headers=admin)
    assert r.status_code == 409 and "Usman" in r.json()["detail"]
    client.post(f"/api/reservations/{taken['id']}/cancel", headers=admin, json={"reason": ""})
    r = client.post(f"/api/reservations/{res['id']}/restore", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "booked" and r.json()["cancel_reason"] == ""

    r = client.post(f"/api/reservations/{other['id']}/no-show", headers=admin)
    assert r.json()["status"] == "no_show"
    assert client.post(f"/api/reservations/{other['id']}/no-show", headers=admin).status_code == 400


def test_seat_reservation_opens_order_and_shows_on_floor_plan(client, admin, floor):
    hm, today = now_hm()
    r = book(client, admin, table_id=floor["P3"], date=today, time=hm, party_size=3, guest_name="Zara",
             guest_phone="0300-2222222", special_requests="High chair")
    assert r.status_code == 201, r.text
    res = r.json()

    tables = {t["id"]: t for t in client.get("/api/tables", headers=admin).json()}
    p3 = tables[floor["P3"]]
    assert p3["next_reservation_id"] == res["id"] and p3["next_reservation_name"] == "Zara"
    assert p3["next_reservation_party"] == 3

    r = client.post(f"/api/reservations/{res['id']}/seat", headers=admin, json={})
    assert r.status_code == 200, r.text
    seated = r.json()
    assert seated["status"] == "seated" and seated["order_no"] and seated["seated_at"]

    order = client.get(f"/api/orders/{seated['order_id']}", headers=admin).json()
    assert order["order_type"] == "dine_in" and order["table_id"] == floor["P3"]
    assert order["guests"] == 3 and order["customer_name"] == "Zara"
    assert res["reservation_no"] in order["notes"] and "High chair" in order["notes"]

    tables = {t["id"]: t for t in client.get("/api/tables", headers=admin).json()}
    assert tables[floor["P3"]]["status"] == "occupied"
    assert tables[floor["P3"]]["open_order_id"] == seated["order_id"]
    assert tables[floor["P3"]]["next_reservation_id"] is None  # no longer a pending booking

    assert client.post(f"/api/reservations/{res['id']}/seat", headers=admin, json={}).status_code == 400
    assert client.post(f"/api/reservations/{res['id']}/cancel", headers=admin, json={"reason": ""}).status_code == 400
    client.post(f"/api/orders/{seated['order_id']}/cancel", headers=admin, json={"reason": "test cleanup"})


def test_seat_without_table_and_busy_table(client, admin, floor):
    hm, today = now_hm()
    res = book(client, admin, date=today, time=hm, party_size=2, guest_name="No table").json()
    r = client.post(f"/api/reservations/{res['id']}/seat", headers=admin, json={})
    assert r.status_code == 400 and "Pick a table" in r.json()["detail"]

    # a table with an open order can't take another party; the booking stays booked
    o = client.post("/api/orders", headers=admin, json={"order_type": "dine_in", "table_id": floor["P2"]}).json()
    r = client.post(f"/api/reservations/{res['id']}/seat", headers=admin, json={"table_id": floor["P2"]})
    assert r.status_code == 400 and "open order" in r.json()["detail"]
    assert client.get(f"/api/reservations/{res['id']}", headers=admin).json()["status"] == "booked"
    client.post(f"/api/orders/{o['id']}/cancel", headers=admin, json={"reason": "test cleanup"})

    r = client.post(f"/api/reservations/{res['id']}/seat", headers=admin, json={"table_id": floor["P2"]})
    assert r.status_code == 200 and r.json()["table_name"] == "P2"
    client.post(f"/api/orders/{r.json()['order_id']}/cancel", headers=admin, json={"reason": "test cleanup"})


def test_waitlist_estimates_warnings_and_seating(client, admin, floor):
    # party of 9 only fits P10
    a = client.post("/api/waitlist", headers=admin, json={"guest_name": "Group A", "party_size": 9}).json()
    b = client.post("/api/waitlist", headers=admin, json={"guest_name": "Group B", "party_size": 9, "guest_phone": "0300-3333333"}).json()
    huge = client.post("/api/waitlist", headers=admin, json={"guest_name": "Wedding", "party_size": 60}).json()
    assert a["quoted_wait_minutes"] == 0  # quoted from the estimate when the host leaves it blank

    board = client.get("/api/waitlist", headers=admin).json()
    turn = board["avg_turn_minutes"]
    entries = {e["id"]: e for e in board["entries"]}
    assert entries[a["id"]]["position"] < entries[b["id"]]["position"]
    assert entries[a["id"]]["estimated_wait_minutes"] == 0
    assert entries[a["id"]]["suggested_table_name"] == "P10"
    assert entries[b["id"]]["estimated_wait_minutes"] >= turn  # waits for A to finish
    assert entries[huge["id"]]["estimated_wait_minutes"] is None  # no table big enough

    # P10 is booked in 30 minutes: seating a walk-in there warns, then can be forced
    soon = datetime.now(TZ) + timedelta(minutes=30)
    bk = book(client, admin, table_id=floor["P10"], date=soon.date().isoformat(), time=soon.strftime("%H:%M"),
              party_size=10, guest_name="Late booking").json()
    r = client.post(f"/api/waitlist/{a['id']}/seat", headers=admin, json={"table_id": floor["P10"]})
    assert r.status_code == 409 and "Late booking" in r.json()["detail"] and "Seat anyway" in r.json()["detail"]
    r = client.post(f"/api/waitlist/{a['id']}/seat", headers=admin, json={"table_id": floor["P10"], "force": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "seated" and r.json()["order_no"] and r.json()["table_name"] == "P10"
    client.post(f"/api/reservations/{bk['id']}/cancel", headers=admin, json={"reason": ""})

    # party bigger than the table also warns
    r = client.post(f"/api/waitlist/{b['id']}/seat", headers=admin, json={"table_id": floor["P4"]})
    assert r.status_code == 409 and "seats 4" in r.json()["detail"]

    assert client.post(f"/api/waitlist/{b['id']}/no-show", headers=admin).json()["status"] == "no_show"
    assert client.post(f"/api/waitlist/{huge['id']}/cancel", headers=admin).json()["status"] == "cancelled"
    assert client.post(f"/api/waitlist/{b['id']}/seat", headers=admin, json={"table_id": floor["P10"]}).status_code == 400

    board = client.get("/api/waitlist", headers=admin, params={"include_done": True}).json()
    statuses = {e["id"]: e["status"] for e in board["entries"]}
    assert statuses[a["id"]] == "seated" and statuses[b["id"]] == "no_show" and statuses[huge["id"]] == "cancelled"
    assert not [e for e in client.get("/api/waitlist", headers=admin).json()["entries"] if e["id"] in statuses]

    order_id = client.get("/api/waitlist", headers=admin, params={"include_done": True}).json()
    seated = next(e for e in order_id["entries"] if e["id"] == a["id"])
    client.post(f"/api/orders/{seated['order_id']}/cancel", headers=admin, json={"reason": "test cleanup"})


def test_kitchen_cannot_use_reservations(client, admin, floor):
    client.post("/api/users", headers=admin, json={"username": "cook7", "full_name": "Cook", "password": "secret123", "role": "kitchen"})
    waiter = client.post("/api/users", headers=admin, json={"username": "waiter7", "full_name": "W", "password": "secret123", "role": "waiter"})
    assert waiter.status_code in (200, 201)
    cook = login(client, "cook7", "secret123")
    assert client.get("/api/reservations", headers=cook).status_code == 403
    assert client.get("/api/waitlist", headers=cook).status_code == 403
    w = login(client, "waiter7", "secret123")
    assert client.get("/api/reservations", headers=w).status_code == 200


def test_host_role_permissions_and_audit(client, admin, floor):
    # a custom role with only the reservations permission can book, but seating opens an order
    r = client.post("/api/roles", headers=admin, json={"key": "host7", "name": "Host", "permissions": ["reservations.manage"]})
    assert r.status_code == 201, r.text
    r = client.post("/api/users", headers=admin, json={"username": "host7", "full_name": "Host", "password": "secret123", "role": "host7"})
    assert r.status_code in (200, 201), r.text
    host = login(client, "host7", "secret123")
    res = book(client, host, table_id=floor["P2"], time="20:30", guest_name="Sana", party_size=2)
    assert res.status_code == 201, res.text
    gone = book(client, host, table_id=floor["P2"], time="22:30", guest_name="Zara", party_size=2).json()
    hm, today = now_hm()
    walk = book(client, admin, table_id=floor["P10"], date=today, time=hm, guest_name="Now", party_size=2).json()
    assert client.post(f"/api/reservations/{walk['id']}/seat", headers=host, json={}).status_code == 403

    # cancelling and no-shows are in the audit log
    client.post(f"/api/reservations/{res.json()['id']}/cancel", headers=host, json={"reason": "Ill"})
    client.post(f"/api/reservations/{gone['id']}/no-show", headers=host)
    rows = client.get("/api/audit", headers=admin, params={"entity_type": "reservation"}).json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    acts = {(x["action"], x["entity_id"]) for x in rows}
    assert ("reservation.cancel", str(res.json()["id"])) in acts
    assert ("reservation.no_show", str(gone["id"])) in acts
    assert ("reservation.create", str(res.json()["id"])) in acts  # bookings made by the host are logged too


def test_booking_seat_restore_and_waitlist_are_audited(client, admin, floor):
    def actions(entity_type, entity_id):
        rows = client.get("/api/audit", headers=admin, params={"entity_type": entity_type, "limit": 500}).json()["items"]
        return {x["action"]: x for x in rows if x["entity_id"] == str(entity_id)}

    hm, today = now_hm()
    seat = book(client, admin, table_id=floor["P6"], date=today, time=hm, guest_name="Audit Seat", party_size=2).json()
    assert "id" in seat, seat
    later = book(client, admin, table_id=floor["P3"], time="12:00", guest_name="Audit Restore", party_size=2).json()

    r = client.post(f"/api/reservations/{seat['id']}/seat", headers=admin, json={})
    assert r.status_code == 200, r.text
    order_no = client.get(f"/api/orders/{r.json()['order_id']}", headers=admin).json()["order_no"]
    acts = actions("reservation", seat["id"])
    assert "Audit Seat" in acts["reservation.create"]["summary"] and "table P6" in acts["reservation.create"]["summary"]
    assert acts["reservation.seat"]["after"]["order_no"] == order_no and "table P6" in acts["reservation.seat"]["summary"]

    client.post(f"/api/reservations/{later['id']}/cancel", headers=admin, json={"reason": "by mistake"})
    assert client.post(f"/api/reservations/{later['id']}/restore", headers=admin).json()["status"] == "booked"
    acts = actions("reservation", later["id"])
    assert {"reservation.create", "reservation.cancel", "reservation.restore"} <= set(acts)
    assert acts["reservation.restore"]["before"] == {"status": "cancelled"}

    # a failed restore (not cancelled) leaves no audit row
    n = client.get("/api/audit", headers=admin, params={"action": "reservation.restore"}).json()["total"]
    assert client.post(f"/api/reservations/{later['id']}/restore", headers=admin).status_code == 400
    assert client.get("/api/audit", headers=admin, params={"action": "reservation.restore"}).json()["total"] == n

    gone = client.post("/api/waitlist", headers=admin, json={"guest_name": "Audit Walk", "party_size": 2}).json()
    lost = client.post("/api/waitlist", headers=admin, json={"guest_name": "Audit Lost", "party_size": 2}).json()
    sat = client.post("/api/waitlist", headers=admin, json={"guest_name": "Audit Sit", "party_size": 2}).json()
    client.post(f"/api/waitlist/{gone['id']}/cancel", headers=admin)
    client.post(f"/api/waitlist/{lost['id']}/no-show", headers=admin)
    r = client.post(f"/api/waitlist/{sat['id']}/seat", headers=admin, json={"table_id": floor["P2"], "force": True})
    assert r.status_code == 200, r.text
    assert "Audit Walk" in actions("waitlist", gone["id"])["waitlist.cancel"]["summary"]
    assert "waitlist.no_show" in actions("waitlist", lost["id"])
    assert actions("waitlist", sat["id"])["waitlist.seat"]["after"]["table"] == "P2"
    labels = client.get("/api/audit/actions", headers=admin).json()
    labels = labels if isinstance(labels, dict) else {x["key"]: x["label"] for x in labels}
    assert labels["reservation.seat"] == "Reservation seated" and labels["waitlist.cancel"] == "Walk-in left the waitlist"

    for order_id in (client.get(f"/api/reservations/{seat['id']}", headers=admin).json()["order_id"], r.json()["order_id"]):
        client.post(f"/api/orders/{order_id}/cancel", headers=admin, json={"reason": "test cleanup"})
