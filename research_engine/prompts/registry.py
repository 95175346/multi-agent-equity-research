"""Immutable prompt releases. One MongoDB pointer per deployment, pinned per task."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re

from pymongo.errors import DuplicateKeyError

from ..settings import get_settings
from .community import community_bundle

ROOT = Path(__file__).parent
COLLECTION = "community_prompt_releases"
_current = ContextVar("research_prompt_bundle", default=None)
_VARIABLE = re.compile(r"\{\{[^{}]+\}\}|\{[a-zA-Z_][a-zA-Z0-9_]*\}")


class ReleaseConflict(ValueError):
    pass


def digest(bundle):
    data = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def active(db):
    col = db[COLLECTION]
    doc = col.find_one({"_id": "active"})
    if not doc:
        profile = get_settings().PROMPT_BOOTSTRAP_PROFILE
        bundle = community_bundle()
        revision = digest(bundle)
        try:
            col.update_one({"_id": revision}, {"$setOnInsert": {
                "bundle": bundle, "profile": profile,
            }}, upsert=True)
            doc = col.find_one_and_update({"_id": "active"}, {"$setOnInsert": {
                "revision": revision, "namespace": "community", "history": [revision],
            }}, upsert=True, return_document=True)
        except DuplicateKeyError:
            doc = col.find_one({"_id": "active"})
            if not doc:
                raise
    if not doc or doc.get("namespace") != "community":
        raise ValueError("请使用独立的 Community 数据库")
    return doc


def load(db, revision):
    doc = db[COLLECTION].find_one({"_id": revision})
    if not doc or "bundle" not in doc or digest(doc["bundle"]) != revision:
        raise ValueError("任务绑定的提示词版本缺失或内容已变更")
    return doc["bundle"]


@contextmanager
def use_release(db, revision):
    token = _current.set(load(db, revision))
    try:
        yield
    finally:
        _current.reset(token)


def bound_template(name):
    bundle = _current.get()
    if bundle is None:
        return None
    if name not in bundle:
        raise ValueError("当前版本缺少所需模板")
    return bundle[name]


def reflection_text(path):
    template = bound_template(path.name)
    if template is None:
        return community_bundle()[path.name]["content"]["system_prompt"]
    return template["content"]["system_prompt"]


def publish(db, expected, *, role=None, field=None, text=None, restore=None):
    """Publish one field or select a historical release with optimistic locking."""
    col = db[COLLECTION]
    head = active(db)
    if head["revision"] != expected:
        raise ReleaseConflict("当前版本已变化，请刷新后重试")
    if restore == "community":
        bundle = community_bundle()
        revision = digest(bundle)
        col.update_one({"_id": revision}, {"$setOnInsert": {
            "bundle": bundle, "profile": "community",
        }}, upsert=True)
        load(db, revision)
    elif restore:
        if restore not in head["history"]:
            raise ValueError("未知历史版本")
        load(db, restore)
        revision = restore
    else:
        bundle = load(db, expected)
        content = bundle.get(role, {}).get("content", {})
        original = content.get(field)
        if not isinstance(original, str) or not isinstance(text, str) or not text.strip():
            raise ValueError("无效的角色、字段或正文")
        if set(_VARIABLE.findall(original)) != set(_VARIABLE.findall(text)):
            raise ValueError("请保留模板变量")
        content[field] = text
        revision = digest(bundle)
        col.update_one({"_id": revision}, {"$setOnInsert": {
            "bundle": bundle, "profile": "custom", "parent": expected,
            "role": role, "field": field, "created_at": datetime.now(timezone.utc),
        }}, upsert=True)
    result = col.update_one({"_id": "active", "revision": expected}, {
        "$set": {"revision": revision}, "$addToSet": {"history": revision},
    })
    if not result.matched_count:
        raise ReleaseConflict("当前版本已变化，请刷新后重试")
    return revision
