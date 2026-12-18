from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from .. import audit
from ..models import User
from ..schemas import SettingsBase, SettingsOut
from ..security import get_current_user, require_permission
from ..utils import get_app_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("", response_model=SettingsOut)
def read_settings(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    s = get_app_settings(db)
    db.commit()
    return s


@router.put("", response_model=SettingsOut)
def update_settings(data: SettingsBase, db: Session = Depends(get_db), user: User = Depends(require_permission("settings.manage"))):
    s = get_app_settings(db)
    new = data.model_dump()
    before, after = audit.changes({k: getattr(s, k) for k in new}, new)
    for key, value in new.items():
        setattr(s, key, value)
    if after:
        audit.record(db, user, "settings.update", entity_type="settings", entity_id=1,
                     summary="Changed " + ", ".join(after), before=before, after=after)
    db.commit()
    return s
