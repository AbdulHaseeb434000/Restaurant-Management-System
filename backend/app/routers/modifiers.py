"""Modifier group editor: groups of options with up-charges, attached to menu items."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from ..database import get_db
from ..models import InventoryItem, MenuItemModifierGroup, ModifierGroup, ModifierOption, User
from ..schemas import ModifierGroupIn, ModifierGroupOut, ModifierOptionOut
from ..security import MANAGERS, get_current_user, require_roles
from ..utils import commit_or_409, get_or_404

router = APIRouter(prefix="/api/menu/modifier-groups", tags=["menu"])


def _load(db: Session, group_id: int) -> ModifierGroup:
    g = db.scalars(
        select(ModifierGroup)
        .where(ModifierGroup.id == group_id)
        .options(selectinload(ModifierGroup.options).joinedload(ModifierOption.inventory_item))
    ).first()
    if not g:
        raise HTTPException(status_code=404, detail="Modifier group not found")
    return g


def _group_out(g: ModifierGroup, item_count: int = 0) -> ModifierGroupOut:
    out = ModifierGroupOut.model_validate(g)
    out.item_count = item_count
    out.options = []
    for o in g.options:
        opt = ModifierOptionOut.model_validate(o)
        opt.inventory_item_name = o.inventory_item.name if o.inventory_item else None
        out.options.append(opt)
    return out


def _item_counts(db: Session) -> dict[int, int]:
    return dict(
        db.execute(
            select(MenuItemModifierGroup.group_id, func.count(MenuItemModifierGroup.menu_item_id))
            .group_by(MenuItemModifierGroup.group_id)
        ).all()
    )


def _validate(db: Session, data: ModifierGroupIn) -> None:
    if data.max_select and data.min_select > data.max_select:
        raise HTTPException(status_code=400, detail="Minimum choices cannot be more than the maximum")
    names = [o.name.strip().lower() for o in data.options]
    if len(set(names)) != len(names):
        raise HTTPException(status_code=400, detail="Two options in this group have the same name")
    available = [o for o in data.options if o.is_available]
    if data.is_active and data.min_select > len(available):
        raise HTTPException(
            status_code=400,
            detail=f"Guests must choose at least {data.min_select}, but only {len(available)} option(s) are available",
        )
    defaults = sum(1 for o in data.options if o.is_default)
    if data.max_select and defaults > data.max_select:
        raise HTTPException(status_code=400, detail=f"At most {data.max_select} option(s) can be pre-selected")
    inv_ids = {o.inventory_item_id for o in data.options if o.inventory_item_id}
    if inv_ids:
        found = set(db.scalars(select(InventoryItem.id).where(InventoryItem.id.in_(inv_ids))))
        if inv_ids - found:
            raise HTTPException(status_code=400, detail=f"Unknown inventory item(s): {sorted(inv_ids - found)}")
    for o in data.options:
        if o.stock_qty and not o.inventory_item_id:
            raise HTTPException(status_code=400, detail=f"'{o.name}': choose the ingredient for the stock quantity")


def _apply(group: ModifierGroup, data: ModifierGroupIn) -> None:
    group.name = data.name.strip()
    group.min_select = data.min_select
    group.max_select = data.max_select
    group.sort_order = data.sort_order
    group.is_active = data.is_active
    existing = {o.id: o for o in group.options}
    keep: list[ModifierOption] = []
    for i, o in enumerate(data.options):
        fields = dict(
            name=o.name.strip(), price=o.price, inventory_item_id=o.inventory_item_id,
            stock_qty=o.stock_qty if o.inventory_item_id else 0, is_default=o.is_default,
            is_available=o.is_available, sort_order=o.sort_order if o.sort_order else i,
        )
        if o.id is not None:
            opt = existing.get(o.id)
            if opt is None:
                raise HTTPException(status_code=400, detail=f"Option #{o.id} is not in this group")
            for k, v in fields.items():
                setattr(opt, k, v)
        else:
            opt = ModifierOption(**fields)
        keep.append(opt)
    # options left out are removed; past orders keep their own copy of the name and price
    group.options = keep


@router.get("", response_model=list[ModifierGroupOut])
def list_groups(include_inactive: bool = False, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    stmt = (
        select(ModifierGroup)
        .options(selectinload(ModifierGroup.options).joinedload(ModifierOption.inventory_item))
        .order_by(ModifierGroup.sort_order, ModifierGroup.name)
    )
    if not include_inactive:
        stmt = stmt.where(ModifierGroup.is_active.is_(True))
    counts = _item_counts(db)
    return [_group_out(g, counts.get(g.id, 0)) for g in db.scalars(stmt).unique()]


@router.get("/{group_id}", response_model=ModifierGroupOut)
def get_group(group_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return _group_out(_load(db, group_id), _item_counts(db).get(group_id, 0))


@router.post("", response_model=ModifierGroupOut, status_code=201)
def create_group(data: ModifierGroupIn, db: Session = Depends(get_db), _: User = Depends(require_roles(*MANAGERS))):
    _validate(db, data)
    g = ModifierGroup()
    g.options = []
    _apply(g, data)
    db.add(g)
    commit_or_409(db, "A modifier group with this name already exists")
    return _group_out(_load(db, g.id))


@router.put("/{group_id}", response_model=ModifierGroupOut)
def update_group(
    group_id: int, data: ModifierGroupIn, db: Session = Depends(get_db), _: User = Depends(require_roles(*MANAGERS))
):
    g = _load(db, group_id)
    _validate(db, data)
    _apply(g, data)
    commit_or_409(db, "A modifier group with this name already exists")
    db.expire_all()
    return _group_out(_load(db, group_id), _item_counts(db).get(group_id, 0))


@router.delete("/{group_id}", status_code=204)
def delete_group(group_id: int, db: Session = Depends(get_db), _: User = Depends(require_roles(*MANAGERS))):
    """Remove the group from every item. Past orders keep their own copy of the chosen options."""
    g = get_or_404(db, ModifierGroup, group_id, "Modifier group")
    db.delete(g)
    commit_or_409(db)
