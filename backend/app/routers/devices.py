"""Device manager: kitchen stations, printers, KDS screens and card readers.

Everything here needs "devices.manage", except pairing a KDS screen (/devices/claim) and asking which
device this screen is (/devices/this), which the kitchen display does with "kitchen.view".
"""

import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit
from .. import devices as svc
from ..database import get_db
from ..device_models import CONNECTIONS, DEVICE_KINDS, Device, DeviceStation, KitchenStation, StationCategory
from ..device_schemas import (
    ClaimIn,
    ClaimOut,
    DeviceIn,
    DeviceOut,
    PairOut,
    StationIn,
    StationOut,
    TestOut,
    ThisDeviceOut,
)
from ..models import MenuCategory, User
from ..security import require_permission

router = APIRouter(prefix="/api", tags=["devices"])

MANAGE = require_permission("devices.manage")
KITCHEN = require_permission("kitchen.view")


# --------------------------------------------------------------------------- helpers

def _station_names(db: Session) -> dict[int, str]:
    return dict(db.execute(select(KitchenStation.id, KitchenStation.name)).all())


def _connection_label(d: Device) -> str:
    return "Browser (paired screen)" if d.kind == "kds_screen" else CONNECTIONS.get(d.connection, d.connection)


def _device_out(db: Session, d: Device, names: dict[int, str] | None = None) -> DeviceOut:
    names = names if names is not None else _station_names(db)
    t = svc.now()
    code_valid = bool(d.pairing_code and d.pairing_expires_at and d.pairing_expires_at > t)
    return DeviceOut(
        id=d.id, name=d.name, kind=d.kind, kind_label=DEVICE_KINDS.get(d.kind, d.kind),
        connection=d.connection, connection_label=_connection_label(d),
        host=d.host, port=d.port, effective_port=svc.default_port(d) if d.connection == "network" else None,
        paper_width=d.paper_width, copies=d.copies, open_drawer=d.open_drawer, provider=d.provider,
        terminal_id=d.terminal_id, notes=d.notes, is_active=d.is_active, station_ids=d.station_ids,
        station_names=[names[s] for s in d.station_ids if s in names], status=svc.status_of(d, t),
        last_seen_at=d.last_seen_at, last_checked_at=d.last_checked_at, last_error=d.last_error,
        paired=bool(d.token_hash), paired_at=d.paired_at,
        pairing_code=d.pairing_code if code_valid else None,
        pairing_expires_at=d.pairing_expires_at if code_valid else None, created_at=d.created_at,
    )


def _get_device(db: Session, device_id: int) -> Device:
    d = db.get(Device, device_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Device not found")
    return d


def _check_stations(db: Session, ids: list[int]) -> list[int]:
    ids = sorted(set(ids))
    found = set(db.scalars(select(KitchenStation.id).where(KitchenStation.id.in_(ids))).all()) if ids else set()
    if missing := [i for i in ids if i not in found]:
        raise HTTPException(status_code=400, detail=f"Unknown kitchen station: {missing[0]}")
    return ids


def _snapshot(d: Device) -> dict:
    return {
        "name": d.name, "kind": d.kind, "connection": d.connection, "host": d.host, "port": d.port,
        "paper_width": d.paper_width, "copies": d.copies, "open_drawer": d.open_drawer, "provider": d.provider,
        "terminal_id": d.terminal_id, "is_active": d.is_active, "station_ids": d.station_ids,
    }


def _apply(d: Device, data: DeviceIn) -> None:
    for field in ("name", "kind", "connection", "host", "port", "paper_width", "copies", "open_drawer",
                  "provider", "terminal_id", "notes", "is_active"):
        setattr(d, field, getattr(data, field))
    d.station_links = [DeviceStation(station_id=s) for s in data.station_ids]
    d.updated_at = svc.now()
    if d.kind != "kds_screen":  # pairing only applies to KDS screens
        d.token_hash = d.pairing_code = d.pairing_expires_at = d.paired_at = None


# --------------------------------------------------------------------------- stations

def _stations_out(db: Session) -> list[StationOut]:
    stations = db.scalars(select(KitchenStation).order_by(KitchenStation.sort_order, KitchenStation.name)).all()
    cats = db.execute(
        select(StationCategory.station_id, MenuCategory.id, MenuCategory.name)
        .join(MenuCategory, MenuCategory.id == StationCategory.category_id)
        .order_by(MenuCategory.sort_order, MenuCategory.name)
    ).all()
    counts = dict(db.execute(select(DeviceStation.station_id, func.count()).group_by(DeviceStation.station_id)).all())
    out = []
    for s in stations:
        mine = [(cid, cname) for sid, cid, cname in cats if sid == s.id]
        out.append(StationOut(id=s.id, name=s.name, sort_order=s.sort_order, is_active=s.is_active,
                              category_ids=[c for c, _ in mine], category_names=[n for _, n in mine],
                              device_count=counts.get(s.id, 0)))
    return out


def _set_categories(db: Session, station: KitchenStation, category_ids: list[int]) -> None:
    ids = sorted(set(category_ids))
    if ids:
        found = set(db.scalars(select(MenuCategory.id).where(MenuCategory.id.in_(ids))).all())
        if missing := [i for i in ids if i not in found]:
            raise HTTPException(status_code=400, detail=f"Unknown menu category: {missing[0]}")
    db.execute(delete(StationCategory).where(
        (StationCategory.station_id == station.id) | (StationCategory.category_id.in_(ids))
    ))
    db.add_all(StationCategory(category_id=c, station_id=station.id) for c in ids)


def _category_names(db: Session, ids: list[int]) -> list[str]:
    if not ids:
        return []
    return list(db.scalars(select(MenuCategory.name).where(MenuCategory.id.in_(ids)).order_by(MenuCategory.name)).all())


@router.get("/stations", response_model=list[StationOut])
def list_stations(db: Session = Depends(get_db), _: User = Depends(MANAGE)):
    return _stations_out(db)


@router.post("/stations", response_model=StationOut, status_code=201)
def create_station(data: StationIn, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    s = KitchenStation(name=data.name, sort_order=data.sort_order, is_active=data.is_active)
    db.add(s)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A station called {data.name} already exists")
    _set_categories(db, s, data.category_ids)
    audit.record(db, user, "station.create", entity_type="station", entity_id=s.id,
                 summary=f"Kitchen station {s.name} added" + (f" ({', '.join(_category_names(db, data.category_ids))})" if data.category_ids else ""),
                 after={"name": s.name, "categories": _category_names(db, data.category_ids), "is_active": s.is_active})
    db.commit()
    return next(x for x in _stations_out(db) if x.id == s.id)


@router.put("/stations/{station_id}", response_model=StationOut)
def update_station(station_id: int, data: StationIn, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    s = db.get(KitchenStation, station_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Station not found")
    old_cats = list(db.scalars(select(StationCategory.category_id).where(StationCategory.station_id == s.id)).all())
    before = {"name": s.name, "sort_order": s.sort_order, "is_active": s.is_active, "categories": _category_names(db, old_cats)}
    s.name, s.sort_order, s.is_active = data.name, data.sort_order, data.is_active
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A station called {data.name} already exists")
    _set_categories(db, s, data.category_ids)
    after = {"name": s.name, "sort_order": s.sort_order, "is_active": s.is_active, "categories": _category_names(db, data.category_ids)}
    b, a = audit.changes(before, after)
    if a:
        audit.record(db, user, "station.update", entity_type="station", entity_id=s.id,
                     summary=f"Kitchen station {s.name} changed: {', '.join(a)}", before=b, after=a)
    db.commit()
    return next(x for x in _stations_out(db) if x.id == s.id)


@router.delete("/stations/{station_id}", status_code=204)
def delete_station(station_id: int, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    s = db.get(KitchenStation, station_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Station not found")
    audit.record(db, user, "station.delete", entity_type="station", entity_id=s.id,
                 summary=f"Kitchen station {s.name} deleted; its categories now go to every kitchen device",
                 before={"name": s.name})
    db.delete(s)  # category links and device links go with it (ON DELETE CASCADE)
    db.commit()


# --------------------------------------------------------------------------- devices

def _all_devices(db: Session) -> list[Device]:
    return list(db.scalars(select(Device).order_by(Device.kind, Device.name)).all())


@router.get("/devices", response_model=list[DeviceOut])
def list_devices(db: Session = Depends(get_db), _: User = Depends(MANAGE)):
    names = _station_names(db)
    return [_device_out(db, d, names) for d in _all_devices(db)]


@router.post("/devices/check", response_model=list[DeviceOut])
def check_devices(db: Session = Depends(get_db), _: User = Depends(MANAGE)):
    """Check every active network device now (TCP connect, 2 s each, all at once) and return the list."""
    devices = _all_devices(db)
    svc.check_devices(devices)
    db.commit()
    names = _station_names(db)
    return [_device_out(db, d, names) for d in devices]


@router.post("/devices", response_model=DeviceOut, status_code=201)
def create_device(data: DeviceIn, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    data.station_ids = _check_stations(db, data.station_ids)
    d = Device(kind=data.kind)
    _apply(d, data)
    db.add(d)
    db.flush()
    where = f" at {d.host}:{svc.default_port(d)}" if svc.is_network(d) else f" ({_connection_label(d)})"
    audit.record(db, user, "device.create", entity_type="device", entity_id=d.id,
                 summary=f"{DEVICE_KINDS[d.kind]} {d.name} added{where}", after=_snapshot(d))
    db.commit()
    return _device_out(db, d)


@router.put("/devices/{device_id}", response_model=DeviceOut)
def update_device(device_id: int, data: DeviceIn, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    d = _get_device(db, device_id)
    data.station_ids = _check_stations(db, data.station_ids)
    before = _snapshot(d)
    moved = (d.connection, d.host, d.port) != (data.connection, data.host, data.port)
    _apply(d, data)
    if moved:  # an old check says nothing about the new address
        d.last_checked_at, d.last_status, d.last_error = None, "", ""
    b, a = audit.changes(before, _snapshot(d))
    if a:
        audit.record(db, user, "device.update", entity_type="device", entity_id=d.id,
                     summary=f"{DEVICE_KINDS[d.kind]} {d.name} changed: {', '.join(a)}", before=b, after=a)
    db.commit()
    return _device_out(db, d)


@router.delete("/devices/{device_id}", status_code=204)
def delete_device(device_id: int, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    d = _get_device(db, device_id)
    audit.record(db, user, "device.delete", entity_type="device", entity_id=d.id,
                 summary=f"{DEVICE_KINDS.get(d.kind, d.kind)} {d.name} deleted", before=_snapshot(d))
    db.delete(d)
    db.commit()


@router.post("/devices/{device_id}/test", response_model=TestOut)
def test_device(device_id: int, db: Session = Depends(get_db), _: User = Depends(MANAGE)):
    """Network printers print a test page; other network devices get a connection check."""
    d = _get_device(db, device_id)
    if not d.is_active:
        raise HTTPException(status_code=400, detail=f"{d.name} is switched off; switch it on to test it")
    try:
        err = svc.test_device(db, d)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"{exc}. Use the print dialog on the computer it is connected to.")
    db.commit()
    return TestOut(ok=not err, error=err, device=_device_out(db, d))


@router.post("/devices/{device_id}/pair", response_model=PairOut)
def start_pairing(device_id: int, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    """Issue a one-time 6-digit code; enter it on the kitchen display to pair that screen."""
    d = _get_device(db, device_id)
    if d.kind != "kds_screen":
        raise HTTPException(status_code=400, detail="Only KDS screens are paired with a code")
    if not d.is_active:
        raise HTTPException(status_code=400, detail=f"{d.name} is switched off; switch it on to pair it")
    d.pairing_code = svc.new_pairing_code(db)
    d.pairing_expires_at = svc.now() + timedelta(minutes=svc.PAIRING_MINUTES)
    db.commit()
    return PairOut(code=d.pairing_code, expires_at=d.pairing_expires_at, device=_device_out(db, d))


@router.post("/devices/{device_id}/unpair", response_model=DeviceOut)
def unpair_device(device_id: int, db: Session = Depends(get_db), user: User = Depends(MANAGE)):
    d = _get_device(db, device_id)
    was_paired = bool(d.token_hash)
    d.token_hash = d.pairing_code = d.pairing_expires_at = d.paired_at = None
    d.last_seen_at = None
    if was_paired:
        audit.record(db, user, "device.unpair", entity_type="device", entity_id=d.id,
                     summary=f"KDS screen {d.name} unpaired; that screen now shows every station until paired again")
    db.commit()
    return _device_out(db, d)


def _this_out(db: Session, d: Device) -> ThisDeviceOut:
    names = _station_names(db)
    return ThisDeviceOut(id=d.id, name=d.name, station_ids=d.station_ids,
                         station_names=[names[s] for s in d.station_ids if s in names])


@router.post("/devices/claim", response_model=ClaimOut)
def claim_pairing(data: ClaimIn, db: Session = Depends(get_db), user: User = Depends(KITCHEN)):
    """Called by a kitchen display: swap a valid pairing code for this screen's device token."""
    d = db.scalar(select(Device).where(Device.pairing_code == data.code).with_for_update())
    if d is None or not d.pairing_expires_at or d.pairing_expires_at <= svc.now() or not d.is_active:
        raise HTTPException(status_code=400, detail="That code is wrong or has expired. Ask a manager for a new one.")
    token = secrets.token_urlsafe(32)
    d.token_hash = svc.hash_token(token)
    d.pairing_code = d.pairing_expires_at = None
    d.paired_at = d.last_seen_at = svc.now()
    audit.record(db, user, "device.pair", entity_type="device", entity_id=d.id,
                 summary=f"KDS screen {d.name} paired")
    db.commit()
    return ClaimOut(token=token, device=_this_out(db, d))


@router.get("/devices/this", response_model=ThisDeviceOut)
def this_device(
    db: Session = Depends(get_db), _: User = Depends(KITCHEN), x_device_token: str | None = Header(default=None)
):
    """Which paired KDS screen sent this request (404 = not paired, or unpaired by a manager)."""
    d = svc.device_for_token(db, x_device_token)
    if d is None:
        raise HTTPException(status_code=404, detail="This screen is not paired")
    d.last_seen_at = svc.now()
    db.commit()
    return _this_out(db, d)
