"""研究版 mem0 适配，支持研究员与经理所需的原样写入和向量检索。"""

from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, replace

from mem0 import Memory
from mem0.configs.base import MemoryConfig
from mem0.configs.embeddings.base import BaseEmbedderConfig
from mem0.embeddings.openai import OpenAIEmbedding
from mem0.memory.storage import SQLiteManager


_MEM0_SEARCH_TOP_K_DEFAULT = 20
_MEM0_VECTOR_OVERFETCH_MINIMUM = 60
_ENTITY_BOOST_WEIGHT = 0.5


@dataclass(frozen=True)
class Hit:
    id: str
    memory: str
    score: float
    metadata: dict
    semantic_score: float | None = None


def unit(vector):
    length = math.hypot(*vector)
    if not length or not math.isfinite(length):
        raise ValueError("无效的记忆向量")
    return [v / length for v in vector]


class MongoVectors:
    """只接收内部构造的过滤条件，先按任务边界筛选，再计算相似度。"""

    def __init__(self, collection):
        self.collection = collection
        collection.create_index([(f"payload.{key}", 1) for key in
                                 ("user_id", "agent_id", "ticker", "scope", "analysis_date")])

    def insert(self, *, vectors, ids, payloads):
        for key, vector, payload in zip(ids, vectors, payloads, strict=True):
            self.collection.insert_one({"_id": key, "vector": unit(vector), "payload": payload})

    def search(self, vector, filters, limit, threshold):
        match = {
            f"payload.{key}": filters[key]
            for key in ("user_id", "agent_id", "ticker", "scope")
            if key in filters
        }
        if "task_id" in filters:
            match["payload.task_id"] = {"$exists": True, "$ne": filters["task_id"]["ne"]}
        if "analysis_date" in filters:
            match["payload.analysis_date"] = {"$lte": filters["analysis_date"]["lte"]}
        if filters.get("scope") == "analysis_insight":
            match["payload.memory_kind"] = "analysis_lesson"

        query = unit(vector)

        def candidates():
            for doc in self.collection.find(match):
                values = doc["vector"]
                if len(values) != len(query):
                    continue
                score = math.fsum(a * b for a, b in zip(query, values))
                if score >= threshold:
                    yield Hit(doc["_id"], doc["payload"]["data"], score, doc["payload"], score)

        return heapq.nlargest(limit, candidates(), key=lambda hit: hit.score)


def rank_hits(hits, *, top_k, threshold, bm25_scores=None, entity_boosts=None):
    """按 mem0 additive scoring 规则给候选打分并截取前 K 条。"""
    bm25_scores = bm25_scores or {}
    entity_boosts = entity_boosts or {}
    max_possible = 1.0 + (1.0 if bm25_scores else 0.0)
    if entity_boosts:
        max_possible += _ENTITY_BOOST_WEIGHT

    ranked = []
    for hit in hits:
        semantic = hit.semantic_score if hit.semantic_score is not None else hit.score
        if semantic < threshold:
            continue
        combined = semantic + bm25_scores.get(hit.id, 0.0) + entity_boosts.get(hit.id, 0.0)
        final_score = min(combined / max_possible, 1.0)
        ranked.append(replace(hit, score=final_score, semantic_score=semantic))
    ranked.sort(key=lambda hit: hit.score, reverse=True)
    return ranked[:top_k]


class ResearchMemoryStore(Memory):
    """mem0 2.2 的同步适配，避免修改全局工厂或连接默认向量库。"""

    def __init__(self, collection, embedder):
        # infer=False 跳过框架的二次事实抽取，反思模型在业务层显式调用。
        self.config = MemoryConfig(history_db_path=":memory:")
        self.api_version = self.config.version
        self.collection_name = collection.name
        self.db = SQLiteManager(":memory:")
        self.embedding_model = embedder
        self.vector_store = MongoVectors(collection)
        self.reranker = None

    def _search_vector_store(self, query, filters, limit, threshold=0.1, **kwargs):
        vector = self.embedding_model.embed(query, "search")
        vector_limit = max(limit * 4, _MEM0_VECTOR_OVERFETCH_MINIMUM)
        semantic_hits = self.vector_store.search(vector, filters, vector_limit, threshold)
        # MongoVectors 没有 keyword_search，且研究记忆未建立实体链接，因此当前有效信号只有语义分数。
        return rank_hits(semantic_hits, top_k=limit, threshold=threshold)

    def store(self, content, *, owner, agent_id, metadata):
        is_lesson = metadata["scope"] == "analysis_insight" or metadata.get("memory_kind") == "debate_lesson"
        role = "assistant" if is_lesson else "user"
        result = self.add([{"role": role, "content": content}], user_id=owner,
                          agent_id=agent_id, run_id=metadata["ticker"], infer=False,
                          metadata=metadata)
        return result["results"][0]["id"]

    def recall(self, query, *, owner, agent_id, request, scope):
        filters = {
            "user_id": owner, "agent_id": agent_id, "scope": scope,
            "ticker": request.symbol, "task_id": {"ne": request.task_id},
            "analysis_date": {"lte": request.analysis_date},
        }
        return self.search(query, filters=filters, top_k=3)["results"]

    def recall_lessons(self, query, *, owner, agent_id, request, limit=3):
        """按原版从多个 scope 取候选，再按 memory_kind 过滤反思教训。"""
        filters = {
            "user_id": owner,
            "agent_id": agent_id,
            "task_id": {"ne": request.task_id},
            "analysis_date": {"lte": request.analysis_date},
        }
        # MemoryService 传给 mem0 的 limit 是额外 kwargs，mem0 2.2.1
        # 仍使用默认 top_k=20。它会向向量库多取 80 条再截为 20 条。
        vector_limit = max(
            _MEM0_SEARCH_TOP_K_DEFAULT * 4,
            _MEM0_VECTOR_OVERFETCH_MINIMUM,
        )
        semantic_hits = self.vector_store.search(
                self.embedding_model.embed(query, "search"),
                filters,
                vector_limit,
                0.1,
            )
        ranked = rank_hits(
            semantic_hits,
            top_k=_MEM0_SEARCH_TOP_K_DEFAULT,
            threshold=0.1,
        )

        # MemoryService 先过滤 scopes，再按 limit=9 截断。
        scoped = [
            item for item in ranked
            if item.metadata.get("scope") in
            {"analysis_insight", "trade_pattern", "agent_experience"}
        ][:max(limit * 3, 9)]

        # reflection_helper 最后筛 lesson 类型并取前三条。
        lessons = [
            item for item in scoped
            if "_lesson" in str(item.metadata.get("memory_kind") or "")
        ]
        return lessons[:limit]


def build_research_memory_service(database):
    """Build the vector store from the independent model catalog and environment."""
    from ..assembly.model_client import get_embedding_api_key, get_embedding_config

    config = get_embedding_config()
    provider = str(config["provider"])
    model = str(config["model_name"])
    url = config.get("base_url")
    if not url:
        raise ValueError("缺少 Embedding 接口地址")
    dimensions = config.get("dimensions") or {
        "text-embedding-v4": 1024,
        "text-embedding-v3": 1024,
        "text-embedding-3-small": 1536,
        "text-embedding-3-large": 3072,
    }.get(model)
    if not isinstance(dimensions, int) or dimensions <= 0:
        raise ValueError("未配置 Embedding 向量维度")
    embedder = OpenAIEmbedding(BaseEmbedderConfig(
        model=model,
        api_key=get_embedding_api_key(provider),
        openai_base_url=url,
        embedding_dims=dimensions,
    ))
    embedder.client = embedder.client.with_options(timeout=20, max_retries=1)
    suffix = re.sub(r"[^a-zA-Z0-9_-]", "_", f"{provider}_{model}_{dimensions}")
    return ResearchMemoryStore(database[f"research_mem_{suffix}"], embedder)
