"""独立研究的分析师共用的模型成稿处理。"""

from collections.abc import Callable, Sequence
import re
from time import sleep
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from openai import APIConnectionError, APIError, APIStatusError

from ..assembly.model_client import expand_thinking_budget
from ..schemas.common import MarketReportAttempt


LENGTH_LIMITS = {"length", "max_tokens", "max_output_tokens"}


class ReportDraftError(RuntimeError):
    def __init__(self, attempts: list[MarketReportAttempt]) -> None:
        self.attempts = attempts
        super().__init__("；".join(attempts[-1].issues))


_VISIBLE_TOOL_PROTOCOL = re.compile(
    r"<[|｜]{1,2}\s*(?:DSML|tool_calls?|function_call)[|｜]{1,2}",
    re.IGNORECASE,
)


def write_report(
    model: Any,
    messages: Sequence[Any],
    prompt: str,
    *,
    check_layout: Callable[[str], list[str]],
    retry_instruction: str,
    recover: bool = False,
    check_post: Callable[[str], list[str]] | None = None,
    retry_condition: Callable[[list[str]], bool] | None = None,
) -> tuple[str, list[MarketReportAttempt]]:
    """保留可用正文。启用恢复的角色可在原材料上补调一次。"""
    attempts: list[MarketReportAttempt] = []
    current_prompt = prompt
    for number in range(2 if recover else 1):
        limit = getattr(model, "max_tokens", None)
        budget = limit if isinstance(limit, int) else None
        try:
            response = model.invoke([*messages, HumanMessage(content=current_prompt)])
        except APIError as exc:
            attempts.append(MarketReportAttempt(max_tokens=budget, issues=[f"模型成稿请求失败（{type(exc).__name__}）"]))
            if recover and number == 0 and _is_retryable_api_error(exc):
                sleep(1)
                continue
            raise ReportDraftError(attempts) from exc

        if not isinstance(response, AIMessage):
            attempts.append(MarketReportAttempt(max_tokens=budget, issues=["模型成稿阶段必须返回 AIMessage"]))
            raise ReportDraftError(attempts)

        report = _text_content(response.content)
        issues = check_layout(report)
        if check_post is not None:
            issues.extend(check_post(report))
        if _VISIBLE_TOOL_PROTOCOL.search(report):
            issues.append("成稿正文包含模型工具调用协议文本；建议检查提示词与成稿上下文")
        if recover and not report.strip():
            issues.append("成稿正文为空")
        attempt = _check_response(response, issues)
        attempt.max_tokens = budget
        attempts.append(attempt)
        usable = report.strip() and not _is_unusable_response(response)
        should_retry = recover and bool(attempt.issues) and (
            retry_condition is None or retry_condition(attempt.issues)
        )
        if usable and (not should_retry or number == 1):
            return report, attempts
        if not recover or number == 1 or attempt.finish_reason in {"refusal", "content_filter"}:
            raise ReportDraftError(attempts)

        if attempt.finish_reason in LENGTH_LIMITS:
            model = expand_thinking_budget(model)
        feedback = "\n".join(f"- {issue}" for issue in attempt.issues)
        current_prompt = (
            f"{prompt}\n\n上次成稿未通过，请只用同一批原始材料重新生成。"
            f"保留完整结构，压缩各段字数，不调用工具。\n{feedback}\n{retry_instruction}"
        )
    raise ReportDraftError(attempts)


def _is_retryable_api_error(error: APIError) -> bool:
    if isinstance(error, APIConnectionError):
        return True
    return isinstance(error, APIStatusError) and (
        error.status_code in {408, 409, 429} or error.status_code >= 500
    )


def _is_unusable_response(response: AIMessage) -> bool:
    if response.additional_kwargs.get("refusal"):
        return True
    if response.response_metadata.get("finish_reason") == "refusal":
        return True
    if response.tool_calls or response.invalid_tool_calls:
        return True
    return False


def _check_response(response: AIMessage, issues: list[str]) -> MarketReportAttempt:
    metadata = response.response_metadata
    reason = metadata.get("finish_reason")
    if not reason and metadata.get("status") == "incomplete":
        details = metadata.get("incomplete_details") or {}
        reason = (details.get("reason") if isinstance(details, dict) else None) or "incomplete"
    if response.additional_kwargs.get("refusal"):
        reason = "refusal"

    if reason and reason not in {"stop", "completed", "end_turn", "stop_sequence"}:
        issues.insert(0, f"模型异常停止（{reason}）")
    if response.tool_calls or response.invalid_tool_calls:
        issues.insert(0, "成稿阶段仍返回工具请求")

    usage = response.usage_metadata or {}
    token_usage = {
        key: usage[key]
        for key in ("input_tokens", "output_tokens", "total_tokens")
        if key in usage
    }
    reasoning = (usage.get("output_token_details") or {}).get("reasoning")
    if reasoning is not None:
        token_usage["reasoning_tokens"] = reasoning
    return MarketReportAttempt(finish_reason=reason, token_usage=token_usage, issues=issues)


def _text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        text_parts = [
            block if isinstance(block, str) else block["text"]
            for block in content
            if isinstance(block, str) or (isinstance(block, dict) and isinstance(block.get("text"), str))
        ]
        return "\n".join(text_parts)
    return str(content or "")
