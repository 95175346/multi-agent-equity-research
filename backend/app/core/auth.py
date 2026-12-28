"""Optional API-key authentication for the single-user deployment."""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import Header, HTTPException

from .config import get_settings


def get_current_user_id(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
    authorization: Optional[str] = Header(default=None),
) -> str:
    configured = get_settings().RESEARCH_API_KEY.strip()
    if not configured:
        return "local"
    supplied = (x_api_key or "").strip()
    if not supplied and authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not secrets.compare_digest(supplied, configured):
        raise HTTPException(status_code=401, detail="API Key 无效")
    return "local"
