from pathlib import Path

import mongomock
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.app.api import prompts as api
from research_engine.prompts import registry as reg
from research_engine.prompts.template_snapshot import _load_snapshot, build_snapshot_prompts


def test_community_equivalence_and_isolation(monkeypatch):
    db = mongomock.MongoClient().test
    bundle = reg.community_bundle()
    version = reg.active(db)["revision"]
    assert len(bundle) == 19 and bundle == reg.load(db, version)
    variables = {"ticker": "000001", "company_name": "测试", "current_date": "2026-11-20"}
    expected = {k: build_snapshot_prompts(k, variables) for k in bundle if k.endswith(".json")}
    with reg.use_release(db, version):
        monkeypatch.setattr(Path, "open", lambda *args, **kw: pytest.fail("unexpected file fallback"))
        for k, v in expected.items():
            assert build_snapshot_prompts(k, variables) == v
        for k in ("analysis_reflection.txt", "debate_reflection.txt"):
            assert reg.reflection_text(Path(k)) == bundle[k]["content"]["system_prompt"]
    assert reg.bound_template(next(iter(bundle))) is None


def test_atomic_release_and_rollback():
    db = mongomock.MongoClient().test
    old = reg.active(db)["revision"]
    role = "market_analyst_v2_neutral_v14.json"
    initial = _load_snapshot(role)["content"]["user_prompt"]
    with reg.use_release(db, old):
        new = reg.publish(db, old, role=role, field="user_prompt", text=initial + " 测试")
        assert _load_snapshot(role)["content"]["user_prompt"] == initial
        with pytest.raises(reg.ReleaseConflict):
            reg.publish(db, old, restore=old)
    assert reg.active(db)["revision"] == new
    with reg.use_release(db, new):
        assert reg.publish(db, new, restore=old) == old
        assert _load_snapshot(role)["content"]["user_prompt"] == initial + " 测试"
    with pytest.raises(ValueError):
        reg.publish(db, old, role=role, field="user_prompt", text="{unexpected_variable}")
    db[reg.COLLECTION].delete_one({"_id": new})
    with pytest.raises(ValueError):
        reg.load(db, new)


def test_prompt_admin(monkeypatch):
    app = FastAPI()
    app.include_router(api.router, prefix="/prompts")
    db = mongomock.MongoClient().test
    app.dependency_overrides[api.get_mongo_db_sync] = lambda: db
    app.dependency_overrides[api.get_current_user_id] = lambda: "local"
    client = TestClient(app)
    settings = api.get_settings()
    monkeypatch.setattr(settings, "PROMPT_ADMIN_KEY", "")
    assert client.get("/prompts").status_code == 403
    monkeypatch.setattr(settings, "PROMPT_ADMIN_KEY", "unit-test")
    assert client.get("/prompts").status_code == 403
    headers = {"X-Prompt-Admin-Key": "unit-test"}
    info = client.get("/prompts", headers=headers).json()["data"]
    assert len(info["templates"]) == 19
    payload = {"expected": info["revision"], "role": "analysis_reflection.txt",
               "field": "system_prompt", "text": info["templates"]["analysis_reflection.txt"]["system_prompt"] + " test"}
    assert client.post("/prompts", json=payload, headers=headers).status_code == 200
    assert client.post("/prompts", json=payload, headers=headers).status_code == 409
