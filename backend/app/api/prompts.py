"""Admin-only access to private research prompts."""
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from backend.app.core.auth import get_current_user_id
from backend.app.core.config import get_settings
from backend.app.core.database import get_mongo_db_sync
from backend.app.core.response import ok
from research_engine.prompts.registry import COLLECTION, active, load, publish, ReleaseConflict


def require_admin(key: str = Header("", alias="X-Prompt-Admin-Key")):
    expected = get_settings().PROMPT_ADMIN_KEY.strip()
    if not expected or not secrets.compare_digest(expected.encode(), key.encode()):
        raise HTTPException(403, "请配置正确的提示词管理员密钥")


router = APIRouter(dependencies=[Depends(get_current_user_id), Depends(require_admin)])


class Change(BaseModel):
    expected: str = Field(pattern="^[0-9a-f]{64}$")
    role: str | None = None
    field: str | None = None
    text: str | None = Field(default=None, max_length=60000)
    restore: str | None = None


@router.get("")
def current(db=Depends(get_mongo_db_sync)):
    head = active(db)
    bundle = load(db, head["revision"])
    profiles = {doc["_id"]: doc["profile"] for doc in db[COLLECTION].find(
        {"_id": {"$in": head["history"]}}, {"profile": 1}
    )}
    return ok({"revision": head["revision"], "history": head["history"], "profiles": profiles,
               "templates": {name: item["content"] for name, item in bundle.items()}})


@router.post("")
def change(payload: Change, db=Depends(get_mongo_db_sync)):
    try:
        return ok({"revision": publish(db, **payload.model_dump())})
    except ReleaseConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
