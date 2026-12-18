"""Roles & Permissions API (admin only) and the read-only permission catalog."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import audit
from ..database import get_db
from ..models import Role, RolePermission, User
from ..permissions import ADMIN_ONLY, ADMIN_ROLE, ALL_KEYS, CATALOG, PERMISSIONS
from ..schemas import PermissionOut, RoleCreate, RoleOut, RoleUpdate
from ..security import require_permission

router = APIRouter(prefix="/api", tags=["roles"])

roles_admin = require_permission("roles.manage")


def _counts(db: Session) -> dict[str, int]:
    return dict(db.execute(select(User.role, func.count(User.id)).group_by(User.role)).all())


def _out(role: Role, counts: dict[str, int]) -> RoleOut:
    locked = role.key == ADMIN_ROLE
    perms = sorted(ALL_KEYS) if locked else sorted(p.permission for p in role.permissions if p.permission in PERMISSIONS)
    return RoleOut(key=role.key, name=role.name, description=role.description, is_system=role.is_system,
                   locked=locked, permissions=perms, user_count=counts.get(role.key, 0))


def _clean(perms: list[str]) -> set[str]:
    unknown = sorted(set(perms) - set(PERMISSIONS))
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown permission(s): {', '.join(unknown)}")
    admin_only = sorted(set(perms) & ADMIN_ONLY)
    if admin_only:
        raise HTTPException(status_code=400, detail=f"Only the admin role can have: {', '.join(admin_only)}")
    return set(perms)


def _load(db: Session, key: str) -> Role:
    role = db.scalar(select(Role).options(selectinload(Role.permissions)).where(Role.key == key))
    if role is None:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


@router.get("/permissions", response_model=list[PermissionOut])
def list_permissions(_: User = Depends(roles_admin)):
    return [PermissionOut(key=p.key, group=p.group, label=p.label, description=p.description,
                          admin_only=p.key in ADMIN_ONLY) for p in CATALOG]


@router.get("/roles", response_model=list[RoleOut])
def list_roles(db: Session = Depends(get_db), _: User = Depends(require_permission("roles.manage", "users.manage"))):
    counts = _counts(db)
    roles = db.scalars(select(Role).options(selectinload(Role.permissions))).all()
    order = {k: i for i, k in enumerate(["admin", "manager", "cashier", "waiter", "kitchen", "storekeeper"])}
    return [_out(r, counts) for r in sorted(roles, key=lambda r: (order.get(r.key, 99), r.name.lower()))]


@router.post("/roles", response_model=RoleOut, status_code=201)
def create_role(data: RoleCreate, db: Session = Depends(get_db), user: User = Depends(roles_admin)):
    if db.get(Role, data.key) is not None:
        raise HTTPException(status_code=409, detail=f"A role with the key '{data.key}' already exists")
    perms = _clean(data.permissions)
    if data.copy_from:
        src = _load(db, data.copy_from)
        perms |= (set(ALL_KEYS) - ADMIN_ONLY) if src.key == ADMIN_ROLE else {p.permission for p in src.permissions}
    role = Role(key=data.key, name=data.name.strip(), description=data.description.strip(), is_system=False)
    role.permissions = [RolePermission(permission=p) for p in sorted(perms & set(PERMISSIONS))]
    db.add(role)
    db.flush()
    audit.record(db, user, "role.create", entity_type="role", entity_id=role.key,
                 summary=f"Created role {role.name} with {len(role.permissions)} permissions",
                 after={"name": role.name, "permissions": sorted(p.permission for p in role.permissions)})
    db.commit()
    return _out(_load(db, role.key), _counts(db))


@router.put("/roles/{key}", response_model=RoleOut)
def update_role(key: str, data: RoleUpdate, db: Session = Depends(get_db), user: User = Depends(roles_admin)):
    role = _load(db, key)
    if role.key == ADMIN_ROLE:
        raise HTTPException(status_code=400, detail="The admin role always has every permission and cannot be changed")
    old_perms = {p.permission for p in role.permissions}
    before: dict = {}
    after: dict = {}
    if data.name is not None and data.name.strip() != role.name:
        before["name"], after["name"] = role.name, data.name.strip()
        role.name = data.name.strip()
    if data.description is not None and data.description.strip() != role.description:
        before["description"], after["description"] = role.description, data.description.strip()
        role.description = data.description.strip()
    if data.permissions is not None:
        new_perms = _clean(data.permissions)
        added, removed = sorted(new_perms - old_perms), sorted(old_perms - new_perms)
        if added or removed:
            role.permissions = [p for p in role.permissions if p.permission in new_perms]
            role.permissions.extend(RolePermission(permission=p) for p in added)
            before["removed"], after["added"] = removed, added
    if after or before:
        parts = []
        if after.get("added"):
            parts.append("added " + ", ".join(after["added"]))
        if before.get("removed"):
            parts.append("removed " + ", ".join(before["removed"]))
        if "name" in after or "description" in after:
            parts.append("renamed / described")
        audit.record(db, user, "role.update", entity_type="role", entity_id=role.key,
                     summary=f"{role.name}: " + "; ".join(parts), before=before, after=after)
    db.commit()
    return _out(_load(db, key), _counts(db))


@router.delete("/roles/{key}", status_code=204)
def delete_role(key: str, db: Session = Depends(get_db), user: User = Depends(roles_admin)):
    role = _load(db, key)
    if role.is_system:
        raise HTTPException(status_code=400, detail="Built-in roles cannot be deleted. You can change their permissions.")
    in_use = _counts(db).get(role.key, 0)
    if in_use:
        raise HTTPException(status_code=400, detail=f"{in_use} user(s) still have this role. Give them another role first.")
    audit.record(db, user, "role.delete", entity_type="role", entity_id=role.key, summary=f"Deleted role {role.name}",
                 before={"name": role.name, "permissions": sorted(p.permission for p in role.permissions)})
    db.delete(role)
    db.commit()
