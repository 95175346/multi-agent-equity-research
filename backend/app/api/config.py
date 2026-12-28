"""Read-only configuration inspection and explicit connection test APIs."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.core.auth import get_current_user_id
from backend.app.core.config import get_settings
from backend.app.core.response import ok
from backend.app.schemas import ConfigTestRequest
from backend.app.services.config_service import (
    build_config_summary,
    build_models_payload,
    build_runtime_health,
    test_config_connection,
)

router = APIRouter()


@router.get("/summary")
def config_summary(_: str = Depends(get_current_user_id)) -> dict:
    return ok(build_config_summary(get_settings()))


@router.get("/health")
async def config_health(_: str = Depends(get_current_user_id)) -> dict:
    return ok(await build_runtime_health(get_settings()))


@router.get("/models")
def config_models(_: str = Depends(get_current_user_id)) -> dict:
    return ok(build_models_payload(get_settings()))


@router.post("/test")
async def config_test(payload: ConfigTestRequest, _: str = Depends(get_current_user_id)) -> dict:
    return ok(await test_config_connection(
        get_settings(),
        target=payload.target,
        model_id=payload.model_id,
    ))
