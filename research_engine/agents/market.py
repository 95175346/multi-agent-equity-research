"""研究版市场分析师的提示词、消息和工具往返。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from ..data.errors import MarketEvidenceError
from ..prompts.market import build_market_analyst_prompts
from ..reports.market_checks import check_market_report, check_report_completeness
from ..reports.writer import ReportDraftError, write_report
from ..schemas.common import MarketReportAttempt, ToolCallRecord
from ..schemas.market import MarketAnalystOutput
from .tool_loop import ToolCallOutcome, run_model_tool_loop
from ..tools.bindings import ToolBindings
from ..tools.identifiers import MARKET_TOOL_ID
from ..tools.execution import ToolExecutionError, execute_bound_tool
from ..tools.registry import ResearchToolRegistry


class MarketReportError(RuntimeError):
    def __init__(self, attempts: list[MarketReportAttempt], tool_call_records: list[ToolCallRecord]) -> None:
        super().__init__("行情已取得，但报告成稿失败：" + "；".join(attempts[-1].issues))
        self.attempts = attempts
        self.tool_call_records = tool_call_records


class MarketAnalystAgent:
    """独立执行提示词组织、模型工具循环和报告成稿的市场分析师。"""

    def __init__(
        self,
        *,
        agent_id: str,
        model: Any,
        tool_registry: ResearchToolRegistry,
        tool_bindings: ToolBindings,
        max_tool_rounds: int = 3,
        max_tool_calls_per_round: int | None = None,
    ) -> None:
        if max_tool_rounds < 1:
            raise ValueError("max_tool_rounds 必须至少为 1")
        self.agent_id = agent_id
        self._model = model
        self._tool_registry = tool_registry
        self._tool_bindings = tool_bindings
        self._max_tool_rounds = max_tool_rounds
        self._max_tool_calls_per_round = max_tool_calls_per_round

    def __call__(self, state: Mapping[str, object]) -> MarketAnalystOutput:
        prompts = build_market_analyst_prompts(state)
        tool_ids = self._tool_bindings.get_tool_ids(self.agent_id)
        if not tool_ids:
            raise ValueError(f"Agent {self.agent_id} 没有绑定任何研究工具")

        tools = [self._tool_registry.get(tool_id) for tool_id in tool_ids]
        messages: list[Any] = [
            SystemMessage(content=prompts.system),
            HumanMessage(content=prompts.user),
        ]
        model_with_tools = self._model.bind_tools([tool.model_schema() for tool in tools])

        def execute_call(call: dict[str, Any]) -> ToolCallOutcome:
            tool_id = call["name"]
            arguments = call["args"]
            if tool_id == MARKET_TOOL_ID and (
                arguments.get("ticker") != state["symbol"]
                or arguments.get("end_date") != state["analysis_date"]
            ):
                raise ValueError("工具请求的股票或日期与当前任务不一致")

            try:
                executed = execute_bound_tool(
                    self._tool_registry,
                    tool_id=tool_id,
                    arguments=arguments,
                    allowed_tool_ids=tool_ids,
                )
                evidence = (
                    executed.value
                    if tool_id == MARKET_TOOL_ID and isinstance(executed.value, dict)
                    else None
                )
                record = ToolCallRecord(
                    tool_name=tool_id,
                    arguments=arguments,
                    success=True,
                    result_preview=executed.content[:300],
                    evidence=evidence,
                )
                return ToolCallOutcome(record=record, content=executed.content)
            except Exception as exc:
                cause = exc.__cause__ if isinstance(exc, ToolExecutionError) else exc
                error = (
                    str(cause) if isinstance(cause, MarketEvidenceError)
                    else str(exc) if isinstance(exc, ToolExecutionError)
                    else f"工具执行失败（{type(exc).__name__}），请检查股票代码和查询日期"
                )
                return ToolCallOutcome(
                    record=ToolCallRecord(
                        tool_name=tool_id,
                        arguments=arguments,
                        success=False,
                        error=error,
                    ),
                    content=error,
                )

        loop_result = run_model_tool_loop(
            agent_id=self.agent_id,
            task_id=str(state.get("task_id") or "") or None,
            model_with_tools=model_with_tools,
            messages=messages,
            allowed_tool_ids=tool_ids,
            max_rounds=self._max_tool_rounds,
            max_calls_per_round=self._max_tool_calls_per_round,
            too_many_calls_error=(
                f"每轮工具调用数不能超过 {self._max_tool_calls_per_round}"
                if self._max_tool_calls_per_round is not None
                else None
            ),
            execute_call=execute_call,
            should_stop=lambda records: any(record.success for record in records),
            no_tool_call_error=lambda records: (
                f"模型未继续取证：{records[-1].error}"
                if records
                else "模型没有请求工具，无法基于行情证据生成报告"
            ),
            exhausted_error=lambda records: (
                f"在 {self._max_tool_rounds} 轮工具请求内未取得有效行情：{records[-1].error}"
            ),
            unbound_tool_error=lambda tool_id: (
                f"工具 {tool_id or '<empty>'} 未绑定给 Agent {self.agent_id}"
            ),
        )
        return self._write_report(loop_result.messages, prompts.analysis, loop_result.records)

    def _write_report(
        self, messages: list[Any], prompt: str, tool_call_records: list[ToolCallRecord]
    ) -> MarketAnalystOutput:
        evidence = next((record.evidence for record in tool_call_records if record.evidence), None)
        try:
            report, attempts = write_report(
                self._model,
                messages,
                prompt,
                check_layout=check_report_completeness,
                retry_instruction=(
                    "请从第一节重新写完整报告，压缩到约 1000 字。"
                    "保留所有大标题和小标题、各组表格或列表和解释段。每组解释压缩为一句，完成后按要求收尾。"
                ),
            )
        except ReportDraftError as exc:
            raise MarketReportError(exc.attempts, tool_call_records) from exc
        layout_checks = attempts[-1].issues if attempts else []
        return MarketAnalystOutput(
            report=report,
            tool_call_records=tool_call_records,
            report_checks=[
                *layout_checks,
                *(check_market_report(report, evidence) if evidence else []),
            ],
            report_attempts=attempts,
        )
