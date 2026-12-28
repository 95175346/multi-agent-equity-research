"""研究 Agent 共用的模型工具往返协议。"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from ..observability import current_task_id
from ..schemas.common import ToolCallRecord


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCallOutcome:
    """角色校验与工具执行后，交还公共循环的消息和记录。"""

    record: ToolCallRecord
    content: str


@dataclass(frozen=True)
class ToolLoopResult:
    """公共工具循环的消息历史和调用记录。"""

    messages: list[Any]
    records: list[ToolCallRecord]


def run_model_tool_loop(
    *,
    agent_id: str,
    task_id: str | None,
    model_with_tools: Any,
    messages: list[Any],
    allowed_tool_ids: Sequence[str],
    max_rounds: int,
    execute_call: Callable[[dict[str, Any]], ToolCallOutcome],
    should_stop: Callable[[list[ToolCallRecord]], bool],
    no_tool_call_error: Callable[[list[ToolCallRecord]], str],
    exhausted_error: Callable[[list[ToolCallRecord]], str],
    max_calls_per_round: int | None = None,
    too_many_calls_error: str | None = None,
    unbound_tool_error: Callable[[str], str] | None = None,
    finish_on_no_tool_call: bool = False,
    allow_direct_response: bool = False,
    finish_after_max_rounds: bool = False,
) -> ToolLoopResult:
    """执行共用的模型请求、工具消息回填和有限轮次控制。

    角色通过 `execute_call` 校验工具参数与结果；循环只管理 LangChain
    消息协议、调用预算、工具路由和可诊断日志。
    """

    if max_rounds < 1:
        raise ValueError("max_rounds 必须至少为 1")
    if max_calls_per_round is not None and max_calls_per_round < 1:
        raise ValueError("max_calls_per_round 必须为正数或 None")

    task_id = task_id or current_task_id()
    records: list[ToolCallRecord] = []
    allowed = set(allowed_tool_ids)

    for round_number in range(1, max_rounds + 1):
        started = perf_counter()
        try:
            response = model_with_tools.invoke(list(messages))
        except Exception as exc:
            logger.exception(
                "Research model request failed task_id=%s agent_id=%s round=%s error_type=%s",
                task_id,
                agent_id,
                round_number,
                type(exc).__name__,
            )
            raise
        logger.info(
            "Research model response task_id=%s agent_id=%s round=%s duration_ms=%d",
            task_id,
            agent_id,
            round_number,
            int((perf_counter() - started) * 1000),
        )

        if not isinstance(response, AIMessage):
            raise TypeError("模型工具选择阶段必须返回 AIMessage")
        if response.invalid_tool_calls:
            raise ValueError("模型返回了无法解析的工具请求")
        if not response.tool_calls:
            if (finish_on_no_tool_call and records) or (allow_direct_response and not records):
                messages.append(response)
                return ToolLoopResult(messages=messages, records=records)
            raise ValueError(no_tool_call_error(records))

        calls = response.tool_calls
        call_ids = [str(call.get("id") or "") for call in calls]
        if not all(call_ids) or len(call_ids) != len(set(call_ids)):
            raise ValueError("工具请求缺少调用 ID 或调用 ID 重复")

        messages.append(response)
        round_records: list[ToolCallRecord] = []
        for call in calls:
            tool_id = str(call.get("name") or "")
            raw_arguments = call.get("args")
            arguments = raw_arguments if isinstance(raw_arguments, dict) else {}

            if tool_id not in allowed:
                message = (
                    unbound_tool_error(tool_id)
                    if unbound_tool_error
                    else f"工具 {tool_id or '<empty>'} 未绑定给 Agent {agent_id}"
                )
                outcome = ToolCallOutcome(
                    record=ToolCallRecord(
                        tool_name=tool_id or "<empty>",
                        arguments=arguments,
                        success=False,
                        error=message,
                    ),
                    content=message,
                )
            elif max_calls_per_round is not None and len(calls) > max_calls_per_round:
                message = too_many_calls_error or (
                    f"本轮工具调用数超过限制 {max_calls_per_round}"
                )
                outcome = ToolCallOutcome(
                    record=ToolCallRecord(
                        tool_name=tool_id,
                        arguments=arguments,
                        success=False,
                        error=message,
                    ),
                    content=message,
                )
            else:
                outcome = execute_call(
                    {"name": tool_id, "id": call_ids[len(round_records)], "args": arguments}
                )

            messages.append(
                ToolMessage(
                    content=outcome.content,
                    tool_call_id=call_ids[len(round_records)],
                    status="error" if not outcome.record.success else "success",
                )
            )
            records.append(outcome.record)
            round_records.append(outcome.record)
            logger.info(
                "Research tool result task_id=%s agent_id=%s round=%s tool_id=%s success=%s",
                task_id,
                agent_id,
                round_number,
                tool_id,
                outcome.record.success,
            )

        if should_stop(round_records):
            return ToolLoopResult(messages=messages, records=records)

        if finish_after_max_rounds and round_number == max_rounds:
            return ToolLoopResult(messages=messages, records=records)

    raise RuntimeError(exhausted_error(records))
