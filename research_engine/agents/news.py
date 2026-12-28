"""新闻分析师 Agent：按原版顺序筛选标题，再按需读取新闻明细。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from ..prompts.news import build_news_prompts
from ..reports.evidence_checks import unavailable_news_report
from ..reports.writer import ReportDraftError, write_report
from ..schemas.common import ToolCallRecord
from ..schemas.news import NewsAnalystOutput, NewsEvidence, NewsEvidenceSection, NewsRequest, NewsToolResult
from ..tools.bindings import ToolBindings
from ..tools.execution import ToolExecutionError, execute_bound_tool
from ..tools.news import DETAILS_TOOL_ID, HEADLINES_TOOL_ID, NEWS_TOOL_IDS
from ..tools.registry import ResearchToolRegistry
from .tool_loop import ToolCallOutcome, run_model_tool_loop


class NewsReportError(ReportDraftError):
    """成稿失败时保留新闻证据和工具调用记录，供节点失败状态使用。"""

    def __init__(self, error: ReportDraftError, evidence: NewsEvidence, records: list[ToolCallRecord]) -> None:
        super().__init__(error.attempts)
        self.evidence = evidence
        self.tool_call_records = records


class _NewsPrefetchPlanner:
    """按原版 V2 代码顺序选择标题工具及最多三条建议展开的新闻。"""

    def __init__(self, ticker: str, requested_date: str) -> None:
        self._ticker = ticker
        self._requested_date = requested_date

    def invoke(self, messages: list[Any]) -> AIMessage:
        completed_ids = {
            message.tool_call_id for message in messages if isinstance(message, ToolMessage)
        }
        if "news-headlines-call" not in completed_ids:
            return AIMessage(
                content="",
                tool_calls=[{
                    "name": HEADLINES_TOOL_ID,
                    "args": {"ticker": self._ticker, "curr_date": self._requested_date, "limit": 12},
                    "id": "news-headlines-call",
                    "type": "tool_call",
                }],
            )
        if "news-details-call" not in completed_ids:
            headline = next(
                message.content for message in messages
                if isinstance(message, ToolMessage) and message.tool_call_id == "news-headlines-call"
            )
            candidates: list[tuple[str, str]] = []
            for match in re.finditer(r"\[news_id:\s*([^\]]+)\]", headline, re.IGNORECASE):
                end = headline.find("[news_id:", match.end())
                item = headline[match.start(): end if end >= 0 else len(headline)]
                action = re.search(r"明细建议[:：]\s*(建议查看|按需查看)", item)
                if action:
                    candidates.append((match.group(1).strip(), action[1]))
            # 与原版保持相同优先级，各组内部沿用标题排序。
            selected = list(dict.fromkeys(
                news_id for priority in ("建议查看", "按需查看")
                for news_id, action in candidates if news_id and action == priority
            ))[:3]
            if selected:
                return AIMessage(
                    content="",
                    tool_calls=[{
                        "name": DETAILS_TOOL_ID,
                        "args": {
                            "ticker": self._ticker,
                            "curr_date": self._requested_date,
                            "news_ids": ",".join(selected),
                        },
                        "id": "news-details-call",
                        "type": "tool_call",
                    }],
                )
        return AIMessage(content="标题与符合条件的明细均已预取。")


class NewsAnalystAgent:
    def __init__(
        self,
        *,
        model: Any,
        tool_registry: ResearchToolRegistry,
        tool_bindings: ToolBindings,
        database=None,
        max_tool_rounds: int = 3,
    ) -> None:
        self._model = model
        self._database = database
        self._tool_registry = tool_registry
        self._tool_bindings = tool_bindings
        self._max_tool_rounds = max_tool_rounds

    def __call__(self, request: NewsRequest | Mapping[str, object]) -> NewsAnalystOutput:
        parsed = NewsRequest.model_validate(request)
        allowed_tool_ids = self._tool_bindings.get_tool_ids("research_news_analyst")
        if set(NEWS_TOOL_IDS) - set(allowed_tool_ids):
            raise ValueError("新闻分析师必须分别绑定标题和明细工具")
        prompts = build_news_prompts(parsed, database=self._database)
        messages = [SystemMessage(content=prompts.system), HumanMessage(content=prompts.user)]
        # 工具调用顺序由原版 V2 Agent 的预取策略决定；报告模型只负责解读工具结果。
        model_with_tools = _NewsPrefetchPlanner(parsed.symbol, parsed.requested_date.isoformat())
        headline_evidence: NewsEvidenceSection | None = None
        detail_evidence: list[NewsEvidenceSection] = []
        permitted_ids: set[str] = set()
        selected_ids: list[str] = []

        def execute_call(call: dict[str, Any]) -> ToolCallOutcome:
            nonlocal headline_evidence, permitted_ids, selected_ids
            tool_id = call["name"]
            arguments = call["args"]
            try:
                if (arguments.get("ticker"), arguments.get("curr_date")) != (
                    parsed.symbol, parsed.requested_date.isoformat(),
                ):
                    raise ValueError("新闻工具请求的股票代码或日期与当前任务不一致")
                if tool_id == DETAILS_TOOL_ID:
                    if headline_evidence is None:
                        raise ValueError("必须先获取新闻标题，才能请求新闻明细")
                    raw_ids = arguments.get("news_ids", "")
                    requested_ids = [value.strip() for value in str(raw_ids).replace("，", ",").split(",") if value.strip()]
                    requested_ids = list(dict.fromkeys(requested_ids))
                    if not requested_ids or len(requested_ids) > 3:
                        raise ValueError("新闻明细一次只能读取 1 至 3 个标题候选")
                    unknown_ids = set(requested_ids) - permitted_ids
                    if unknown_ids:
                        raise ValueError("新闻明细只能使用标题工具返回的 news_id")
                    selected_ids.extend(value for value in requested_ids if value not in selected_ids)

                executed = execute_bound_tool(
                    self._tool_registry,
                    tool_id=tool_id,
                    arguments=arguments,
                    allowed_tool_ids=allowed_tool_ids,
                )
                result = NewsToolResult.model_validate(executed.value)
                if tool_id == HEADLINES_TOOL_ID:
                    headline_evidence = result.evidence
                    permitted_ids = set(result.news_ids)
                else:
                    detail_evidence.append(result.evidence)
                # 原版两个新闻工具直接把 Markdown 返回给模型；结构化状态只进入研究记录。
                content = result.tool_text
                record = ToolCallRecord(
                    tool_name=tool_id,
                    arguments=arguments,
                    success=True,
                    result_preview=result.tool_text[:300],
                    evidence={
                        "status": result.evidence.status,
                        "source": result.evidence.source,
                        "news_ids": result.news_ids,
                    },
                )
                return ToolCallOutcome(record=record, content=content)
            except (ValidationError, ValueError, ToolExecutionError) as exc:
                error = str(exc)
                record = ToolCallRecord(
                    tool_name=tool_id,
                    arguments=arguments if isinstance(arguments, dict) else {},
                    success=False,
                    error=error,
                )
                return ToolCallOutcome(record=record, content=error)

        loop = run_model_tool_loop(
            agent_id="research_news_analyst",
            task_id=None,
            model_with_tools=model_with_tools,
            messages=messages,
            allowed_tool_ids=allowed_tool_ids,
            max_rounds=self._max_tool_rounds,
            max_calls_per_round=1,
            too_many_calls_error="新闻分析每轮只能调用一个标题或明细工具",
            execute_call=execute_call,
            should_stop=lambda _: False,
            no_tool_call_error=lambda _: "模型没有请求新闻标题工具",
            exhausted_error=lambda records: f"{self._max_tool_rounds} 轮新闻取证未完成：{records[-1].error}",
            unbound_tool_error=lambda tool_id: f"新闻分析师未绑定工具 {tool_id}",
            finish_on_no_tool_call=True,
            finish_after_max_rounds=True,
        )
        if headline_evidence is None:
            raise ValueError("新闻标题工具没有产生证据")
        evidence = NewsEvidence(
            symbol=parsed.symbol,
            requested_date=parsed.requested_date,
            headlines=headline_evidence,
            details=detail_evidence,
            selected_news_ids=selected_ids,
        )
        if headline_evidence.status != "available":
            return NewsAnalystOutput(
                report=unavailable_news_report(parsed.requested_date, headline_evidence.status),
                evidence=evidence, tool_call_records=loop.records,
            )
        try:
            # 原版 V2 将预取结果作为一条用户消息交给成稿模型，研究版也按此边界整理。
            evidence_parts = ["新闻标题与明细已预取。没有展开的新闻只能按标题信息分析，不得补写细节。"]
            evidence_parts.append(f"### 新闻标题候选\n{headline_evidence.data or headline_evidence.reason}")
            for index, section in enumerate(detail_evidence, start=1):
                evidence_parts.append(f"### 已获取的新闻明细 {index}\n{section.data or section.reason}")
            if not detail_evidence:
                evidence_parts.append("### 明细选择说明\n标题结果中没有符合原版筛选规则的候选，或明细工具尚无可用结果。")
            report_messages = [
                *messages,
                HumanMessage(content="\n\n".join(evidence_parts)),
                HumanMessage(content="新闻工具结果已经提供。不要再请求工具，直接输出最终中文 Markdown 研究报告。"),
            ]
            report, attempts = write_report(
                self._model, report_messages, prompts.analysis,
                check_layout=lambda _: [], retry_instruction="",
            )
        except ReportDraftError as exc:
            raise NewsReportError(exc, evidence, loop.records) from exc
        return NewsAnalystOutput(
            report=report,
            evidence=evidence,
            tool_call_records=loop.records,
            report_attempts=attempts,
        )
