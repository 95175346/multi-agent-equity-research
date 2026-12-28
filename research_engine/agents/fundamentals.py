"""通过绑定的取证工具执行研究版基本面分析。"""

from collections.abc import Mapping
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from ..prompts.fundamentals import (
    build_fundamentals_analyst_prompts,
)
from ..reports.fundamentals_checks import check_fundamentals_report_layout
from ..reports.metric_scope import historical_percentile_summary
from ..reports.writer import ReportDraftError, write_report
from ..reports.evidence_checks import financial_checks, reviewed_text
from ..schemas.common import ToolCallRecord
from ..schemas.fundamentals import (
    FundamentalsAnalystOutput,
    FundamentalsEvidence,
    FundamentalsRequest,
)
from ..tools.bindings import ToolBindings
from ..tools.identifiers import FUNDAMENTALS_ANALYST_ID, FUNDAMENTALS_TOOL_ID
from ..tools.execution import ToolExecutionError, execute_bound_tool
from ..tools.registry import ResearchToolRegistry
from ..tools.serialization import serialize_tool_result
from .tool_loop import ToolCallOutcome, run_model_tool_loop



class FundamentalsReportError(ReportDraftError):
    """成稿失败时保留已取得的证据，供图节点记录。"""

    def __init__(
        self,
        error: ReportDraftError,
        evidence: FundamentalsEvidence,
        records: list[ToolCallRecord],
    ) -> None:
        super().__init__(error.attempts)
        self.evidence = evidence
        self.tool_call_records = records


class FundamentalsAnalystAgent:
    def __init__(
        self,
        *,
        model: Any,
        tool_registry: ResearchToolRegistry,
        tool_bindings: ToolBindings,
        max_tool_rounds: int = 2,
        max_tool_calls_per_round: int | None = 1,
    ) -> None:
        if max_tool_rounds < 1:
            raise ValueError("max_tool_rounds 必须至少为 1")
        self._model = model
        self._tool_registry = tool_registry
        self._tool_bindings = tool_bindings
        self._max_tool_rounds = max_tool_rounds
        self._max_tool_calls_per_round = max_tool_calls_per_round

    def __call__(
        self, request: FundamentalsRequest | Mapping[str, object]
    ) -> FundamentalsAnalystOutput:
        request = FundamentalsRequest.model_validate(request)
        tool_ids = self._tool_bindings.get_tool_ids(FUNDAMENTALS_ANALYST_ID)
        if FUNDAMENTALS_TOOL_ID not in tool_ids:
            raise ValueError("基本面分析师未绑定证据工具")
        tool = self._tool_registry.get(FUNDAMENTALS_TOOL_ID)
        model_with_tools = self._model.bind_tools([tool.model_schema()])
        system_prompt, user_prompt, analysis_prompt = build_fundamentals_analyst_prompts(request)
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt),
        ]
        evidence = None

        def execute_call(call: dict[str, Any]) -> ToolCallOutcome:
            nonlocal evidence
            arguments = call["args"]
            try:
                supplied = FundamentalsRequest.model_validate(arguments)
                if supplied != request:
                    raise ValueError("工具请求的股票或日期与当前任务不一致")
                executed = execute_bound_tool(
                    self._tool_registry,
                    tool_id=tool.tool_id,
                    arguments=arguments,
                    allowed_tool_ids=tool_ids,
                )
                result = FundamentalsEvidence.model_validate(executed.value)
                if (result.symbol, result.requested_date) != (request.symbol, request.requested_date):
                    raise ValueError("工具返回的股票或日期与当前任务不一致")
                if not self._has_evidence(result):
                    raise ValueError("各证据组均未提供可用数据")
                evidence = result
                content = serialize_tool_result(result.model_dump(mode="json"))
                record = ToolCallRecord(
                    tool_name=call["name"],
                    arguments=arguments,
                    success=True,
                    result_preview=content[:300],
                )
                return ToolCallOutcome(record=record, content=content)
            except ValidationError:
                error = "工具参数或证据结构校验失败"
            except ToolExecutionError as exc:
                error = str(exc)
            except ValueError as exc:
                error = str(exc)
            record = ToolCallRecord(
                tool_name=call["name"],
                arguments=arguments,
                success=False,
                error=error,
            )
            return ToolCallOutcome(record=record, content=error)

        loop_result = run_model_tool_loop(
            agent_id=FUNDAMENTALS_ANALYST_ID,
            task_id=None,
            model_with_tools=model_with_tools,
            messages=messages,
            allowed_tool_ids=tool_ids,
            max_rounds=self._max_tool_rounds,
            max_calls_per_round=self._max_tool_calls_per_round,
            too_many_calls_error=(
                f"每轮只允许请求 {self._max_tool_calls_per_round} 次已绑定的基本面证据工具"
                if self._max_tool_calls_per_round is not None
                else None
            ),
            execute_call=execute_call,
            should_stop=lambda round_records: evidence is not None,
            no_tool_call_error=lambda _: "模型没有请求基本面证据工具",
            exhausted_error=lambda records: (
                f"{self._max_tool_rounds} 轮取证未取得可用的基本面证据：{records[-1].error}"
            ),
            unbound_tool_error=lambda _: "每轮只请求一次已绑定的基本面证据工具",
        )
        records = loop_result.records
        messages = loop_result.messages
        if evidence is None:
            raise RuntimeError("基本面取证循环结束但未记录有效证据")

        checks = financial_checks(evidence.financial_snapshot.data)
        percentile_scope = historical_percentile_summary(
            evidence.historical_valuation.data if evidence.historical_valuation.data else None
        )

        try:
            prompt = analysis_prompt + checks.instruction
            if percentile_scope:
                prompt += "\n\n" + percentile_scope
            report, attempts = write_report(
                self._model,
                messages,
                prompt,
                check_layout=check_fundamentals_report_layout,
                retry_instruction=(
                    "用原证据简写全文。保留全部章节和小节，每处正文最多两句。"
                    "若涉及历史分位，严格按确定性解释写方向；不得把高百分位写成低位。"
                ),
                recover=True,
                # 与原版一致，内容质量告警不触发重写或节点失败。
                retry_condition=lambda issues: False,
            )
        except ReportDraftError as exc:
            raise FundamentalsReportError(exc, evidence, records) from exc

        report, conflicts = reviewed_text(report, checks, percentile_scope=percentile_scope)
        attempts[-1].issues.extend(conflicts)
        report_checks = list(attempts[-1].issues)
        if conflicts:
            report_checks.append("已隔离冲突内容并附工具证据摘要")
        return FundamentalsAnalystOutput(
            fundamentals_report=report,
            evidence=evidence,
            tool_call_records=records,
            report_checks=report_checks,
            report_attempts=attempts,
        )

    @staticmethod
    def _has_evidence(evidence: FundamentalsEvidence) -> bool:
        sections = (
            evidence.company,
            evidence.financial_snapshot,
            evidence.quarterly_statement,
            evidence.cash_flow,
            evidence.valuation_snapshot,
            evidence.historical_valuation,
            evidence.peer_comparison,
        )
        return any(section.status == "available" for section in sections)
