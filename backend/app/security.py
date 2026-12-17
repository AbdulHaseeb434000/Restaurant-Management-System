from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import User
from .permissions import ADMIN_ROLE, permissions_for_role

ALGORITHM = "HS256"
ROLES = ["admin", "manager", "cashier", "waiter", "kitchen", "storekeeper"]

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def create_access_token(user: User) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {"sub": str(user.id), "role": user.role, "exp": expire}
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def get_current_user(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        user_id = int(payload.get("sub"))
    except (JWTError, TypeError, ValueError):
        raise credentials_error
    user = db.get(User, user_id)
    if not user or not user.is_active:
        raise credentials_error
    user.perms = permissions_for_role(db, user.role)  # loaded once per request
    return user


def user_permissions(user: User) -> frozenset[str]:
    """Permission keys of a user; loads them if the user did not come through get_current_user."""
    perms = getattr(user, "perms", None)
    if perms is None:
        from sqlalchemy.orm import object_session

        db = object_session(user)
        perms = permissions_for_role(db, user.role) if db is not None else frozenset()
        user.perms = perms
    return perms


def has_perm(user: User, *perms: str) -> bool:
    """True if the user holds any of the given permissions. Admin always does."""
    if user.role == ADMIN_ROLE:
        return True
    held = user_permissions(user)
    return any(p in held for p in perms)


def require_permission(*perms: str):
    """Dependency factory: the user needs at least one of the permissions. Admin always passes."""

    def checker(user: User = Depends(get_current_user)) -> User:
        if not has_perm(user, *perms):
            raise HTTPException(status_code=403, detail="You do not have permission for this action")
        return user

    return checker


def require_roles(*roles: str):
    """Old role-name check, kept so older code still runs. New code uses require_permission,
    which follows the Roles & Permissions screen. Admin always passes."""

    allowed = set(roles) | {"admin"}

    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status_code=403, detail="You do not have permission for this action")
        return user

    return checker


# Common role groups
MANAGERS = ("manager",)
FRONT_OF_HOUSE = ("manager", "cashier", "waiter")
CASHIERS = ("manager", "cashier")
KITCHEN = ("manager", "kitchen", "cashier", "waiter")
STORE = ("manager", "storekeeper")
