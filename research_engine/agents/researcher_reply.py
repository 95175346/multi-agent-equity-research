"""多空研究员共用的发言恢复和调用记录。"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from openai import APIError

from ..assembly.model_client import expand_thinking_budget
from ..reports.evidence_checks import NEWS_CONFLICT, reviewed_text
from ..reports.writer import LENGTH_LIMITS, _check_response, _text_content, _VISIBLE_TOOL_PROTOCOL
from ..schemas.common import MarketReportAttempt


class ResearcherReplyError(ValueError):
    def __init__(self, message: str, attempt: MarketReportAttempt):
        super().__init__(message)
        self.model_attempt = attempt


def researcher_reply(model, role: str, system: str, user: str, checks) -> tuple[str, MarketReportAttempt]:
    """空答和新闻证据纠错共用一次补调。拒答及工具请求直接拦截。"""
    history = []
    prompt = user
    for number in range(2):
        limit = getattr(model, "max_tokens", None)
        budget = limit if isinstance(limit, int) else None
        try:
            response = model.invoke([SystemMessage(content=system), HumanMessage(content=prompt)])
        except APIError as exc:
            exc.model_attempt = MarketReportAttempt(
                max_tokens=budget, issues=[f"模型请求失败（{type(exc).__name__}）"], retry_history=history,
            )
            raise
        if not isinstance(response, AIMessage):
            raise TypeError(f"{role}模型必须返回 AIMessage")
        attempt = _check_response(response, [])
        attempt.max_tokens = budget
        attempt.retry_history = history
        if attempt.finish_reason in {"refusal", "content_filter"}:
            raise ResearcherReplyError(f"{role}模型拒绝生成研究报告", attempt)
        report = _text_content(response.content).strip()
        if response.tool_calls or response.invalid_tool_calls or _VISIBLE_TOOL_PROTOCOL.search(report):
            raise ResearcherReplyError(f"{role}没有工具绑定，模型响应不能包含工具调用", attempt)
        if report:
            if attempt.finish_reason in LENGTH_LIMITS:
                attempt.issues = ["模型因长度上限停止，非空正文可能不完整"]
            report, conflicts = reviewed_text(report, checks)
            if conflicts:
                attempt.issues.extend(conflicts)
                if number == 0 and conflicts == [NEWS_CONFLICT]:
                    history.append(attempt.model_dump(exclude={"retry_history"}))
                    prompt = user + (
                        "\n\n上次发言将新闻数据缺失当作事件结论。请基于其他有效证据重新给出完整发言。"
                        "新闻部分只写“未取得有效标题，事件情况待核实”，删除由此推导的情绪和经营判断。"
                    )
                    continue
                attempt.issues.append("已隔离冲突内容并附工具证据摘要")
            return report, attempt

        attempt.issues.append("模型响应没有报告正文")
        if number == 0:
            history.append(attempt.model_dump(exclude={"retry_history"}))
            if attempt.finish_reason in LENGTH_LIMITS:
                model = expand_thinking_budget(model)
            prompt = user + "\n\n上次未返回正文。请依据同一批材料精简论证，直接给出完整发言。"
    raise ResearcherReplyError(f"{role}模型没有生成报告正文", attempt)
