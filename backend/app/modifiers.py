"""Menu modifiers: groups of options (Size, Add-ons, Spice level...) attached to menu items.

A guest's choices are checked against the item's groups (allowed options, min / max per group)
and copied onto the order line, so later menu edits never change a past order.
"""

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from .models import MenuItem, MenuItemModifierGroup, ModifierGroup, ModifierOption, OrderItem, OrderItemModifier

ZERO = Decimal(0)


def group_ids_by_item(db: Session, item_ids: list[int] | None = None) -> dict[int, list[int]]:
    """Attached modifier group ids per menu item, in display order."""
    stmt = select(MenuItemModifierGroup.menu_item_id, MenuItemModifierGroup.group_id).order_by(
        MenuItemModifierGroup.menu_item_id, MenuItemModifierGroup.sort_order, MenuItemModifierGroup.group_id
    )
    if item_ids is not None:
        if not item_ids:
            return {}
        stmt = stmt.where(MenuItemModifierGroup.menu_item_id.in_(item_ids))
    out: dict[int, list[int]] = {}
    for item_id, group_id in db.execute(stmt):
        out.setdefault(item_id, []).append(group_id)
    return out


def set_item_groups(db: Session, item: MenuItem, group_ids: list[int]) -> None:
    """Replace the groups attached to a menu item (order of the list = display order)."""
    ordered = list(dict.fromkeys(group_ids))  # drop repeats, keep order
    if ordered:
        found = set(db.scalars(select(ModifierGroup.id).where(ModifierGroup.id.in_(ordered))))
        missing = [g for g in ordered if g not in found]
        if missing:
            raise HTTPException(status_code=400, detail=f"Unknown modifier group(s): {missing}")
    db.execute(delete(MenuItemModifierGroup).where(MenuItemModifierGroup.menu_item_id == item.id))
    db.add_all(MenuItemModifierGroup(menu_item_id=item.id, group_id=g, sort_order=i) for i, g in enumerate(ordered))


def describe_rule(group: ModifierGroup) -> str:
    lo, hi = group.min_select, group.max_select
    if hi and lo == hi:
        return f"exactly {lo}"
    if lo and hi:
        return f"{lo} to {hi}"
    if lo:
        return f"at least {lo}"
    if hi:
        return f"up to {hi}"
    return "any number"


def resolve_selection(db: Session, item: MenuItem, option_ids: list[int]) -> list[ModifierOption]:
    """Check a guest's choices for one menu item and return the options in display order.

    Raises 400 when an option is not offered with the item, is unavailable, is picked twice,
    or a group's minimum / maximum is not met. Items without groups accept no options.
    """
    if len(set(option_ids)) != len(option_ids):
        raise HTTPException(status_code=400, detail=f"An option was chosen twice for '{item.name}'")
    link_rows = db.execute(
        select(MenuItemModifierGroup.group_id)
        .join(ModifierGroup, ModifierGroup.id == MenuItemModifierGroup.group_id)
        .where(MenuItemModifierGroup.menu_item_id == item.id, ModifierGroup.is_active.is_(True))
        .order_by(MenuItemModifierGroup.sort_order, MenuItemModifierGroup.group_id)
    ).all()
    group_order = [r[0] for r in link_rows]
    if not group_order and not option_ids:
        return []
    groups = {
        g.id: g
        for g in db.scalars(
            select(ModifierGroup).where(ModifierGroup.id.in_(group_order)).options(selectinload(ModifierGroup.options))
        )
    } if group_order else {}
    by_id = {o.id: o for g in groups.values() for o in g.options}
    chosen: dict[int, list[ModifierOption]] = {g: [] for g in group_order}
    for oid in option_ids:
        opt = by_id.get(oid)
        if opt is None:
            name = db.scalar(select(ModifierOption.name).where(ModifierOption.id == oid))
            label = f"'{name}'" if name else f"Option #{oid}"
            raise HTTPException(status_code=400, detail=f"{label} is not offered with '{item.name}'")
        if not opt.is_available:
            raise HTTPException(status_code=400, detail=f"'{opt.name}' is currently unavailable")
        chosen[opt.group_id].append(opt)
    for gid in group_order:
        g, picked = groups[gid], chosen[gid]
        too_few = len(picked) < g.min_select
        too_many = g.max_select and len(picked) > g.max_select
        if too_few or too_many:
            raise HTTPException(
                status_code=400,
                detail=f"Choose {describe_rule(g)} from '{g.name}' for '{item.name}' ({len(picked)} chosen)",
            )
    return [o for gid in group_order for o in sorted(chosen[gid], key=lambda o: (o.sort_order, o.id))]


def snapshot(options: list[ModifierOption]) -> list[OrderItemModifier]:
    """Copies of the chosen options for an order line (name, price and stock use at sale time)."""
    return [
        OrderItemModifier(
            option_id=o.id, group_name=o.group.name, option_name=o.name, price=o.price,
            inventory_item_id=o.inventory_item_id if o.stock_qty else None, stock_qty=o.stock_qty or ZERO,
        )
        for o in options
    ]


def copy_modifiers(line: OrderItem) -> list[OrderItemModifier]:
    """Copies of a line's modifiers, for a split (partial void) line."""
    return [
        OrderItemModifier(
            option_id=m.option_id, group_name=m.group_name, option_name=m.option_name, price=m.price,
            inventory_item_id=m.inventory_item_id, stock_qty=m.stock_qty,
        )
        for m in line.modifiers
    ]


def selection_key(option_ids) -> tuple:
    return tuple(sorted(i for i in option_ids if i is not None))
