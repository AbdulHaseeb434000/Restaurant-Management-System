from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..database import get_db
from ..models import Role, User
from ..permissions import ADMIN_ROLE, permissions_for_role
from ..schemas import MeOut, PasswordChange, Token, UserCreate, UserOut, UserUpdate
from ..security import (
    create_access_token,
    get_current_user,
    hash_password,
    require_permission,
    user_permissions,
    verify_password,
)
from ..utils import commit_or_409, get_or_404

router = APIRouter(prefix="/api", tags=["auth"])

users_admin = require_permission("users.manage")


def _me(db: Session, user: User, perms: frozenset[str]) -> MeOut:
    role = db.get(Role, user.role)
    return MeOut.model_validate(user).model_copy(
        update={"role_name": role.name if role else user.role, "permissions": sorted(perms)}
    )


@router.post("/auth/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.username == form.username.strip().lower()))
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="User account is disabled")
    return Token(access_token=create_access_token(user), user=_me(db, user, permissions_for_role(db, user.role)))


@router.get("/auth/me", response_model=MeOut)
def me(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _me(db, user, user_permissions(user))


@router.post("/auth/change-password", status_code=204)
def change_password(data: PasswordChange, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    user.password_hash = hash_password(data.new_password)
    db.commit()


def _check_role(db: Session, role: str) -> None:
    if db.get(Role, role) is None:
        raise HTTPException(status_code=400, detail=f"Unknown role '{role}'. Add it on the Roles & Permissions screen first.")


def _snapshot(user: User) -> dict:
    return {"full_name": user.full_name, "role": user.role, "is_active": user.is_active, "hourly_rate": user.hourly_rate}


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(users_admin)):
    return db.scalars(select(User).order_by(User.id)).all()


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(data: UserCreate, db: Session = Depends(get_db), current: User = Depends(users_admin)):
    _check_role(db, data.role)
    user = User(
        username=data.username.strip().lower(),
        full_name=data.full_name,
        password_hash=hash_password(data.password),
        role=data.role,
        is_active=data.is_active,
        hourly_rate=data.hourly_rate,
    )
    if db.scalar(select(User.id).where(User.username == user.username)) is not None:
        raise HTTPException(status_code=409, detail="Username already exists")
    db.add(user)
    db.flush()
    audit.record(db, current, "user.create", entity_type="user", entity_id=user.id,
                 summary=f"Created user {user.username} ({user.full_name}) as {user.role}", after=_snapshot(user))
    commit_or_409(db, "Username already exists")
    return user


@router.put("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int, data: UserUpdate, db: Session = Depends(get_db), current: User = Depends(users_admin)
):
    user = get_or_404(db, User, user_id, "User")
    if user.id == current.id and (data.is_active is False or (data.role and data.role != ADMIN_ROLE)):
        raise HTTPException(status_code=400, detail="You cannot deactivate or demote your own account")
    if data.role is not None:
        _check_role(db, data.role)
    old = _snapshot(user)
    if data.full_name is not None:
        user.full_name = data.full_name
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
    if data.hourly_rate is not None:
        user.hourly_rate = data.hourly_rate
    if data.password:
        user.password_hash = hash_password(data.password)
    before, after = audit.changes(old, _snapshot(user))
    if data.password:
        after["password"] = "reset"  # never the password itself
    if after:
        audit.record(db, current, "user.update", entity_type="user", entity_id=user.id,
                     summary=f"Changed {user.username}: {', '.join(after)}", before=before, after=after)
    db.commit()
    return user
