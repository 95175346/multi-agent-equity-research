"""分析师汇合后只筛选一次材料，供多空双方独立构造首轮输入。"""

from collections.abc import Mapping
from typing import Any, Literal, TypeVar, TypedDict

from ..reports.evidence_checks import EvidenceChecks, financial_checks, unavailable_news_report
from ..schemas.fundamentals import FundamentalMetric

from ..schemas.researcher import RESEARCH_REPORT_ORDER, ResearcherOpeningInput, ResearchReportField
from .state import DebateState, Stance
from ..workflow.models import REPORT_FIELDS


ReportStatus = Literal["available", "disabled", "failed", "empty", "missing"]


class ResearcherHandoff(TypedDict):
    # 状态供工作流诊断。只有 reports 中的正文会交给研究员。
    report_status: dict[ResearchReportField, ReportStatus]
    reports: dict[ResearchReportField, str]


_ANALYST_BY_REPORT = {field: name for name, field in REPORT_FIELDS.items()}
_Input = TypeVar("_Input", bound=ResearcherOpeningInput)


def build_researcher_handoff(state: Mapping[str, Any]) -> ResearcherHandoff:
    """只认本次启用分支的正式结果，不从顶层正文、工具证据或原版成品补齐。"""

    enabled = state.get("enabled_analysts") or ()
    branches = state.get("branch_results") or {}
    statuses: dict[ResearchReportField, ReportStatus] = {}
    reports: dict[ResearchReportField, str] = {}
    for field in RESEARCH_REPORT_ORDER:
        analyst = _ANALYST_BY_REPORT[field]
        if field in ("chip_report", "valuation_report") and analyst not in enabled:
            continue
        branch = branches.get(analyst)
        if analyst not in enabled:
            statuses[field] = "disabled"
        elif not isinstance(branch, Mapping) or branch.get("status") not in ("completed", "failed"):
            statuses[field] = "missing"
        elif branch["status"] == "failed":
            statuses[field] = "failed"
        else:
            text = branch.get("report")
            if isinstance(text, str) and text.strip():
                statuses[field] = "available"
                # 老归档可能在标题缺失时生成了推断。保留分支原文，只规范交接给后续角色的材料。
                if field == "news_report":
                    headlines = (branch.get("evidence") or {}).get("headlines") or {}
                    if headlines.get("status") in ("missing", "error"):
                        text = unavailable_news_report(state.get("analysis_date") or "", headlines["status"])
                reports[field] = text.strip()
            else:
                statuses[field] = "empty"

    # 全部不可用也要保留第一阶段的失败结果，不能在 join 中抛错中止整张图。
    return {"report_status": statuses, "reports": reports}


def build_evidence_checks(state: Mapping[str, Any]) -> EvidenceChecks:
    """只读本任务启用分支的结构化证据。旧存档没有证据时不推算财务数字。"""
    enabled = state.get("enabled_analysts") or ()
    branches = state.get("branch_results") or {}
    fund = branches.get("fundamentals_analyst") or {}
    checks = EvidenceChecks()
    if "fundamentals_analyst" in enabled and fund.get("status") == "completed":
        snapshot = (fund.get("evidence") or {}).get("financial_snapshot") or {}
        if snapshot.get("status") == "available":
            checks = financial_checks({
                key: FundamentalMetric.model_validate(value)
                for key, value in snapshot["data"].items()
                if key in {"operating_cash_flow", "net_profit_attributable"}
            })
    news = branches.get("news_analyst") or {}
    headlines = (news.get("evidence") or {}).get("headlines") or {}
    missing = "news_analyst" in enabled and (
        news.get("status") != "completed" or headlines.get("status") in ("missing", "error")
    )
    return checks.model_copy(update={"news_unavailable": missing})


def build_opening_input(state: Mapping[str, Any], input_type: type[_Input]) -> _Input:
    """主图读取 join 的快照，独立 CLI 没有经过 join，沿用同一套筛选规则。"""

    if "researcher_handoff" in state:
        handoff = state["researcher_handoff"]
        if handoff is None:
            raise ValueError("分析师尚未汇合，不能启动首轮研究")
    else:
        handoff = build_researcher_handoff(state)

    # 每一方单独校验并持有自己的字典。空材料会在 Schema 校验时被拦截。
    return input_type(
        task_id=str(state.get("task_id") or ""),
        symbol=str(state.get("symbol") or ""),
        analysis_date=str(state.get("analysis_date") or ""),
        company_name=str(state.get("company_name") or state.get("symbol") or ""),
        market_name=str(state.get("market_name") or "中国A股"),
        currency_name=str(state.get("currency_name") or "人民币"),
        currency_symbol=str(state.get("currency_symbol") or "¥"),
        reports=handoff["reports"],
        checks=build_evidence_checks(state),
    )


def build_sequential_input(
    state: Mapping[str, Any],
    input_type: type[_Input],
    speaker: Stance,
) -> _Input:
    """从已保存的讨论历史构造下一位研究员的上下文输入。"""

    debate = DebateState.model_validate(state.get("investment_debate_state"))
    if debate.status != "running" or debate.phase != "sequential":
        raise ValueError("只有进行中的轮流讨论可以构造后续发言")
    if not debate.next_speakers or debate.next_speakers[0] != speaker:
        expected = debate.next_speakers[0] if debate.next_speakers else "无"
        raise ValueError(f"当前应由 {expected} 发言，不能构造 {speaker} 输入")

    prior_turns = debate.turn_history
    opponent_turns = [turn for turn in prior_turns if turn.speaker != speaker]
    if not opponent_turns:
        raise ValueError("后续发言缺少对方此前的研究观点")

    history_lines = [f"当前为第{debate.round_number}轮，以下为此前完整讨论记录："]
    history_lines.extend(
        f"第{turn.round_number}轮｜{turn.speaker}｜{turn.status}\n{turn.output_text}"
        for turn in prior_turns
    )
    historical_context = "\n\n".join(history_lines)
    return input_type(
        task_id=str(state.get("task_id") or ""),
        symbol=str(state.get("symbol") or ""),
        analysis_date=str(state.get("analysis_date") or ""),
        company_name=str(state.get("company_name") or state.get("symbol") or ""),
        market_name=str(state.get("market_name") or "中国A股"),
        currency_name=str(state.get("currency_name") or "人民币"),
        currency_symbol=str(state.get("currency_symbol") or "¥"),
        reports=debate.shared_reports,
        checks=build_evidence_checks(state),
        round_number=debate.round_number,
        historical_context=historical_context,
        opponent_latest_report=opponent_turns[-1].output_text,
    )
