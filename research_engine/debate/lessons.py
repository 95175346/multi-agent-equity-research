"""多空研究员反思记忆，复用 mem0 接口并使用研究专属集合。"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from ..prompts.registry import reflection_text
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from ..schemas.researcher import ResearcherOpeningInput


logger = logging.getLogger(__name__)
REFLECTION_PROMPT = Path(__file__).parent.parent / "prompts" / "analysis_reflection.txt"


def build_memory_query(request: ResearcherOpeningInput) -> str:
    """仿照原版用股票和各分析师报告摘要构造当前情境查询。"""
    parts = [f"股票代码: {request.symbol}"]
    # 原版多空节点只收集六份字符串报告，公司名仍用于研究提示词。
    # 检索顺序独立于工作流 State 的报告排列。
    for field in ("market_report", "news_report", "fundamentals_report",
                  "sentiment_report", "sector_report", "index_report"):
        report = request.reports.get(field)
        if not report:
            continue
        summary = report[:300]
        if len(report) > 300:
            summary += "..."
        parts.append(f"{field}摘要: {summary}")

    # 两路召回共用同一段文本，只在字段之间插入真实换行。
    query = "\n".join(parts)
    if len(query) > 2000:
        query = query[:2000] + "..."
    return query


class Lesson(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    reasoning: str = Field(min_length=1)
    improvement: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    query: str = Field(min_length=1)


def reflect(model, request, turn) -> str:
    """反思只读取这次发言，独立生成四字段 JSON。"""
    if model is None:
        raise ValueError("未配置可用反思模型")
    stance = {"bull": "乐观", "bear": "审慎"}[turn.speaker]
    text = turn.output_text
    if len(text) > 2000:
        text = text[:2000] + "\n...(内容已截断)"
    prompt = (f"## 股票：{request.symbol}，分析日期：{request.analysis_date}\n\n"
              f"### 研究立场：{stance}\n\n### 分析报告\n{text}")
    response = model.invoke([
        SystemMessage(content=reflection_text(REFLECTION_PROMPT)),
        HumanMessage(content=prompt),
    ])
    if response.tool_calls or response.invalid_tool_calls or response.response_metadata.get("finish_reason") == "length":
        raise ValueError("反思未完整返回")
    return parse_lesson(response.content)


def parse_lesson(content: str) -> str:
    """单次发言和整场辩论共用四字段契约，反思材料由各自的调用方选择。"""
    if not isinstance(content, str):
        raise ValueError("反思模型未返回文本")
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", content, re.IGNORECASE)
    if fenced:
        content = fenced.group(1)
    start, end = content.find("{"), content.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("反思模型未返回 JSON 对象")
    return Lesson.model_validate_json(content[start:end + 1]).model_dump_json()


class ResearcherMemory:
    """首轮和接续轮共享此包装。任务内讨论历史仍由图维护。"""

    def __init__(self, service, model, owner: str, role: str):
        self.service = service
        self.model = model
        self.owner = f"research:{owner}"
        self.agent_id = f"research_{role}"

    def _recall(self, request, query, scope, trace):
        raw = scope == "agent_experience"
        prefix = "report_memory" if raw else "lesson_memory"
        trace[prefix + "_ids"] = ""
        if self.service is None:
            trace[prefix + "_recall"] = "unavailable"
            return ""
        try:
            if not raw and hasattr(self.service, "recall_lessons"):
                hits = self.service.recall_lessons(
                    query,
                    owner=self.owner,
                    agent_id=self.agent_id,
                    request=request,
                    limit=3,
                )
            else:
                hits = self.service.recall(
                    query,
                    owner=self.owner,
                    agent_id=self.agent_id,
                    request=request,
                    scope=scope,
                )
            lines, ids = [], []
            for item in hits:
                if raw:
                    if item.score <= 0.7:
                        continue
                    line = f"[相似度: {item.score:.2f}] {item.memory}"
                elif item.metadata.get("reflection_success"):
                    lesson = Lesson.model_validate_json(item.memory)
                    line = f"[分析教训] {lesson.summary} 改进：{lesson.improvement}"
                else:
                    line = f"[反思失败，历史原文] {item.memory[:300]}"
                lines.append(line)
                ids.append(item.id)
            trace[prefix + "_ids"] = ",".join(ids)
            trace[prefix + "_recall"] = "hit" if lines else "empty"
            if lines:
                body = "\n".join(lines)
                return "【历史经验】\n" + body if raw else ("【历史教训】\n" + body)[:1500]
        except Exception as exc:
            trace[prefix + "_recall"] = "failed"
            logger.warning("召回失败 scope=%s type=%s", scope, type(exc).__name__)
        return ""

    def _save(self, text, metadata, trace, key, status):
        try:
            saved_id = self.service.store(text, owner=self.owner, agent_id=self.agent_id,
                                          metadata=metadata)
            trace[key] = status if saved_id else "failed"
        except Exception as exc:
            trace[key] = "failed"
            logger.warning("记忆写入失败 key=%s type=%s", key, type(exc).__name__)

    def run(self, agent, request: ResearcherOpeningInput):
        query = build_memory_query(request)
        trace = {}
        reports = self._recall(request, query, "agent_experience", trace)
        lessons = self._recall(request, query, "analysis_insight", trace)
        context = "\n\n".join(part for part in (lessons, reports) if part)
        # 只有研究员正常返回后才写入长期记忆。主模型失败仍交给节点处理。
        result = agent(request.model_copy(update={"past_lessons": context}))
        turn = result.turn
        if self.service is None:
            trace.update(report_memory_write="skipped", memory_write="skipped")
        else:
            meta = dict(ticker=request.symbol, task_id=request.task_id, stance=turn.speaker,
                        analysis_date=request.analysis_date, round_number=request.round_number)
            # 原文按股票建立对象索引。保留研究来源和任务轮次，方便逐条回读。
            report_meta = dict(meta, scope="agent_experience", symbol=request.symbol,
                               object_type="stock", object_key=request.symbol,
                               source="research_agent_memory_runtime")
            self._save(turn.output_text, report_meta,
                       trace, "report_memory_write", "saved")
            try:
                content = reflect(self.model, request, turn)
                success = True
            except Exception as exc:
                logger.warning("反思降级 type=%s", type(exc).__name__)
                content, success = turn.output_text, False
            self._save(content, dict(meta, scope="analysis_insight", memory_kind="analysis_lesson",
                                     reflection_success=success,
                                     source="reflection"), trace, "memory_write",
                       "reflected" if success else "fallback")
        turn.input_snapshot.update(trace)
        return result
