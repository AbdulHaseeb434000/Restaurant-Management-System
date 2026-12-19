"""Audit log: one row per sensitive action (who, what, when, before and after).

`record()` only adds the row to the session, so it is saved in the same commit as the action it
describes: if the action fails and rolls back, no audit row is left behind.
"""

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from .models import AuditLog, User

# Action keys and the labels the Audit Log screen shows. Keep keys stable; they are stored.
ACTIONS: dict[str, str] = {
    "user.create": "User created",
    "user.update": "User changed",
    "role.create": "Role created",
    "role.update": "Role permissions changed",
    "role.delete": "Role deleted",
    "menu.price_change": "Menu price changed",
    "menu.item_create": "Menu item added",
    "menu.item_delete": "Menu item deleted",
    "modifier_group.create": "Modifier group added",
    "modifier_group.update": "Modifier group changed",
    "modifier_group.delete": "Modifier group deleted",
    "order.discount": "Discount given",
    "order.item_void": "Item voided",
    "order.cancel": "Order cancelled",
    "order.reopen": "Order reopened",
    "order.payment_delete": "Payment removed",
    "reservation.create": "Reservation booked",
    "reservation.seat": "Reservation seated",
    "reservation.cancel": "Reservation cancelled",
    "reservation.no_show": "Reservation marked no-show",
    "reservation.restore": "Reservation restored",
    "waitlist.seat": "Walk-in seated",
    "waitlist.no_show": "Walk-in marked no-show",
    "waitlist.cancel": "Walk-in left the waitlist",
    "stock.adjustment": "Stock adjusted",
    "purchase_order.approve": "Purchase order approved",
    "purchase_order.cancel": "Purchase order cancelled",
    "shift.close": "Cash shift closed",
    "shift.review": "Cash shift reviewed",
    "settings.update": "Settings changed",
    "device.create": "Device added",
    "device.update": "Device changed",
    "device.delete": "Device deleted",
    "device.pair": "KDS screen paired",
    "device.unpair": "KDS screen unpaired",
    "drawer.open": "Cash drawer opened with a receipt",
    "station.create": "Kitchen station added",
    "station.update": "Kitchen station changed",
    "station.delete": "Kitchen station deleted",
    "proposal.approve": "AI proposal approved",
    "proposal.reject": "AI proposal rejected",
    "ai_insights.run": "AI morning brief run",
    "ai.order_parse": "AI read a pasted order",
    "loss_scan.run": "Loss prevention scan run",
    "alert.acknowledge": "Alert acknowledged",
    "alert.dismiss": "Alert dismissed",
    "alert.reopen": "Alert reopened",
    "ai.menu_engineering": "AI menu engineering run",
    "online_order.submit": "Customer placed an online order",
    "online_order.accept": "Online order accepted",
    "online_order.reject": "Online order rejected",
    "backup.restore": "Backup restored",
}


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


def _dump(value: Any) -> str:
    if value is None or value == {}:
        return ""
    return json.dumps(_plain(value), ensure_ascii=False, sort_keys=True)


def record(
    db: Session,
    user: User | None,
    action: str,
    *,
    entity_type: str = "",
    entity_id: Any = "",
    summary: str = "",
    before: Any = None,
    after: Any = None,
    source: str = "user",
    agent: str = "",
) -> AuditLog:
    row = AuditLog(
        user_id=user.id if user else None,
        user_name=user.full_name if user else "",
        user_role=user.role if user else "",
        action=action,
        entity_type=entity_type,
        entity_id="" if entity_id is None else str(entity_id),
        summary=summary[:500],
        before=_dump(before),
        after=_dump(after),
        source=source,
        agent=agent[:60],
    )
    db.add(row)
    return row


def changes(old: dict, new: dict) -> tuple[dict, dict]:
    """Only the fields that differ, as (before, after)."""
    keys = [k for k in new if _plain(old.get(k)) != _plain(new.get(k))]
    return {k: old.get(k) for k in keys}, {k: new.get(k) for k in keys}
