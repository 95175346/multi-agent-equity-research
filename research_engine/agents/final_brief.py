"""独立研究整合员。只负责把上游结果整理成用户版简报。"""

from __future__ import annotations

from time import perf_counter
from typing import Any

from ..prompts.final_brief import PROMPT_SNAPSHOT_ID, build_final_brief_messages
from ..reports.metric_scope import metric_scope_issues, repair_metric_scope_text
from ..reports.writer import write_report
from ..schemas.common import MarketReportAttempt
from ..schemas.final_brief import FinalBriefInput, FinalBriefOutput


_REQUIRED_HEADINGS = (
    "## 一句话结论",
    "## 为什么这么看",
    "## 当前判断的限制",
    "## 后续关注",
)


def _check_layout(report: str) -> list[str]:
    issues = []
    positions = [report.find(heading) for heading in _REQUIRED_HEADINGS]
    for heading, position in zip(_REQUIRED_HEADINGS, positions):
        if position < 0:
            issues.append(f"缺少章节：{heading}")
    if positions != sorted(position for position in positions if position >= 0):
        issues.append("章节顺序不符合整合员输出契约")
    return issues


class FinalBriefAgent:
    """无工具的整合员，单次调用模型并保留调用摘要。"""

    agent_id = "research_final_brief"

    def __init__(self, *, model: Any) -> None:
        if not callable(getattr(model, "invoke", None)):
            raise ValueError("研究整合员需要可调用的聊天模型")
        self._model = model

    def __call__(self, request: FinalBriefInput) -> FinalBriefOutput:
        request = FinalBriefInput.model_validate(request)
        started = perf_counter()
        messages = build_final_brief_messages(request)
        try:
            report, attempts = write_report(
                self._model,
                messages[:1],
                messages[1].content,
                check_layout=_check_layout,
                retry_instruction=(
                    "补齐四个章节并保持内容来自本次输入材料。"
                    "若出现指标口径问题，只修正指标名称、数值、方向、窗口和样本数，保留四节结构。"
                ),
                recover=bool(request.metric_scope.strip()),
                check_post=lambda draft: metric_scope_issues(
                    draft, request.metric_scope,
                    require_window_coverage=True, require_peer_statistics=True,
                ),
                retry_condition=lambda issues: any(
                    word in issue for issue in issues
                    for word in ("历史分位", "静态PE", "窗口", "多窗口", "估值比较", "同业统计", "同业对比")
                ),
            )
        except Exception:
            raise

        metric_issues = metric_scope_issues(
            report, request.metric_scope,
            require_window_coverage=True, require_peer_statistics=True,
        )
        repaired = False
        if metric_issues:
            report, repaired = repair_metric_scope_text(report, request.metric_scope)
        remaining_metric_issues = metric_scope_issues(
            report, request.metric_scope,
            require_window_coverage=True, require_peer_statistics=True,
        )
        duration_ms = round((perf_counter() - started) * 1000)
        non_metric_issues = [
            issue for issue in attempts[-1].issues
            if issue not in metric_issues and issue not in remaining_metric_issues
        ]
        issues = list(dict.fromkeys((*non_metric_issues, *remaining_metric_issues)))
        retry_history = [
            attempt.model_dump(exclude={"retry_history"}) for attempt in attempts[:-1]
        ] + list(attempts[-1].retry_history)
        attempt = attempts[-1].model_copy(update={
            "model": getattr(self._model, "model_name", None),
            "max_tokens": getattr(self._model, "max_tokens", None),
            "duration_ms": duration_ms,
            "issues": issues,
            "retry_history": retry_history,
        })
        return FinalBriefOutput(
            task_id=request.task_id,
            trader_investment_plan=report,
            prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
            model_attempt=attempt,
            metric_scope_repaired=repaired,
        )
