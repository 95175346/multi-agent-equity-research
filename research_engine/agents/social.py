"""社交媒体分析师 Agent：执行单工具取证，再基于同一证据成稿。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from ..prompts.social import build_social_prompts
from ..reports.writer import ReportDraftError, write_report
from ..reports.social_checks import check_social_report
from ..schemas.common import ToolCallRecord
from ..schemas.social import SocialAnalystOutput, SocialEvidence, SocialRequest, SocialToolResult
from ..tools.bindings import ToolBindings
from ..tools.execution import ToolExecutionError, execute_bound_tool
from ..tools.social import SOCIAL_TOOL_ID
from ..tools.registry import ResearchToolRegistry
from ..tools.serialization import serialize_tool_result
from .tool_loop import ToolCallOutcome, run_model_tool_loop


class SocialReportError(ReportDraftError):
    """成稿失败时保留已获取的情绪证据与工具记录。"""

    def __init__(self, error: ReportDraftError, evidence: SocialEvidence, records: list[ToolCallRecord]) -> None:
        super().__init__(error.attempts)
        self.evidence = evidence
        self.tool_call_records = records


class SocialMediaAnalystAgent:
    def __init__(self, *, model: Any, tool_registry: ResearchToolRegistry,
                 tool_bindings: ToolBindings, max_tool_rounds: int = 2, database=None) -> None:
        self._model = model
        self._database = database
        self._tool_registry = tool_registry
        self._tool_bindings = tool_bindings
        self._max_tool_rounds = max_tool_rounds

    def __call__(self, request: SocialRequest | Mapping[str, object]) -> SocialAnalystOutput:
        parsed = SocialRequest.model_validate(request)
        agent_id = "research_social_analyst"
        allowed_tool_ids = self._tool_bindings.get_tool_ids(agent_id)
        if SOCIAL_TOOL_ID not in allowed_tool_ids:
            raise ValueError("社交媒体分析师缺少 get_stock_sentiment_unified 工具绑定")
        tool = self._tool_registry.get(SOCIAL_TOOL_ID)
        prompts = build_social_prompts(parsed, database=self._database)
        messages = [SystemMessage(content=prompts.system), HumanMessage(content=prompts.user)]
        model_with_tools = self._model.bind_tools([tool.model_schema()])
        captured: SocialEvidence | None = None

        def execute_call(call: dict[str, Any]) -> ToolCallOutcome:
            nonlocal captured
            arguments = call["args"]
            try:
                if (arguments.get("ticker"), arguments.get("curr_date")) != (
                    parsed.symbol, parsed.requested_date.isoformat(),
                ):
                    raise ValueError("情绪工具请求的股票代码或日期与当前任务不一致")
                executed = execute_bound_tool(
                    self._tool_registry, tool_id=call["name"], arguments=arguments,
                    allowed_tool_ids=allowed_tool_ids,
                )
                result = SocialToolResult.model_validate(executed.value)
                if (result.evidence.symbol, result.evidence.requested_date.isoformat()) != (
                    parsed.symbol, parsed.requested_date.isoformat(),
                ):
                    raise ValueError("情绪工具返回证据与当前任务不一致")
                captured = result.evidence
                evidence = result.evidence.model_dump(mode="json")
                record = ToolCallRecord(
                    tool_name=call["name"], arguments=arguments, success=True,
                    result_preview=result.tool_text[:300], evidence=evidence,
                )
                content = serialize_tool_result({"tool_text": result.tool_text, "evidence": evidence})
                return ToolCallOutcome(record=record, content=content)
            except (ValidationError, ValueError, ToolExecutionError) as exc:
                record = ToolCallRecord(
                    tool_name=call.get("name", SOCIAL_TOOL_ID),
                    arguments=arguments if isinstance(arguments, dict) else {},
                    success=False, error=str(exc),
                )
                return ToolCallOutcome(record=record, content=str(exc))

        loop = run_model_tool_loop(
            agent_id=agent_id, task_id=None, model_with_tools=model_with_tools,
            messages=messages, allowed_tool_ids=allowed_tool_ids,
            max_rounds=self._max_tool_rounds, max_calls_per_round=1,
            too_many_calls_error="社交媒体分析师单轮只能调用一次情绪工具",
            execute_call=execute_call, should_stop=lambda _: False,
            no_tool_call_error=lambda _: "模型没有请求社交情绪取证工具",
            exhausted_error=lambda records: f"情绪取证未完成：{records[-1].error}",
            unbound_tool_error=lambda tool_id: f"工具 {tool_id} 未绑定给社交媒体分析师",
            finish_on_no_tool_call=True, finish_after_max_rounds=True,
        )
        if captured is None:
            raise ValueError("社交情绪工具没有产生结构化证据")
        if captured.status != "available":
            reason = "情绪查询失败" if captured.status == "error" else "未取得可用情绪样本"
            return SocialAnalystOutput(
                report=(f"## 情绪数据可用性\n截至 {parsed.requested_date}，{reason}。"
                        "无法评估关注度或情绪方向，本项不参与方向判断。"),
                evidence=captured, tool_call_records=loop.records,
            )
        try:
            report, attempts = write_report(
                self._model, loop.messages, prompts.analysis,
                check_layout=lambda _: [], retry_instruction="",
            )
        except ReportDraftError as exc:
            raise SocialReportError(exc, captured, loop.records) from exc
        return SocialAnalystOutput(
            report=report, evidence=captured,
            tool_call_records=loop.records,
            report_checks=check_social_report(report, captured),
            report_attempts=attempts,
        )
