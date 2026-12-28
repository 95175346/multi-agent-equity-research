"""风险角色报告检查、诊断告警和成稿恢复。"""

import re
from collections.abc import Callable
from typing import Any

from langchain_core.messages import SystemMessage

from ..reports.metric_scope import repair_peer_coverage_text
from ..reports.writer import ReportDraftError, write_report
from ..risk.handoff import RiskHandoff
from ..schemas.common import MarketReportAttempt

_TRADE = re.compile(
    r"买入|卖出|加仓|减仓|清仓|建仓|止损|止盈|目标价|建议持有|风险收益比"
    r"|(?:价格|股价|价位)(?:分析)?区间|(?:上涨|下跌|收益)空间|仓位(?:比例)?[为至：:]?\d"
    r"|\d+(?:\.\d+)?元?(?:至|到|[-~～—])\d+(?:\.\d+)?元"
)
_DIRECT_ADVICE = re.compile(
    r"(?:建议|应当|请|可以|立即|操作[：:]?)(?:投资者)?(?:逢低|逢高|分批|适当)?"
    r"(?:买入|卖出|加仓|减仓|清仓|建仓|止损|止盈|持有)"
    r"|(?:买入|卖出|加仓|减仓|清仓|建仓)(?=并|该股|本股|这只股票)"
    r"|(?:^|[。；！？\n])(?:买入|卖出|加仓|减仓|清仓|建仓)"
)
_QUALITY_CLAIM = re.compile(
    r"(?:盈利质量|利润(?:实现|兑现)?质量|回款效率|资金回笼效率)(?:优异|良好|极高|较高|高企|优秀)"
)
# 仅排除明确标为推断过度的引文，保留同句或下文中模型自己的肯定断言。
_CHALLENGED_QUOTE = re.compile(r'(?:"[^"\n]+"|“[^”\n]+”)(?:的说法|的判断)?被过度延伸')
# 防御方会先列出待反驳的假设，再解释为何不成立。仅排除该假设和有反驳语境的转述。
_HYPOTHESIS = re.compile(
    r"(?m)^(?:\d+[.、])?假设[^。！？；\n]{1,60}(?:等同于|意味着|说明|证明)盈利质量(?:优异|良好|优秀)。"
)
_DISPUTED_QUOTE = re.compile(
    r'["“][^"”\n]{1,48}["”]这一[^，。！？；\n]{0,16}会被削弱'
    r'|(?:叙事|观点|报告)仍将[^。！？；\n]{1,24}作为["“][^"”\n]{1,48}["”]的(?:核心)?论据'
)
_ATTRIBUTED_CLAIM = re.compile(
    r'最脆弱的(?:前提|假设)[^。！？；\n]{0,52}?把[^，,。！？；\n]{1,80}解读为盈利质量(?:优异|良好|优秀)'
    r'|(?:材料|报告)[^，,。！？；\n]{0,12}将其解读为“[^”\n]{1,48}”(?=[，,][^。！？；\n]{0,40}过度)'
    r'|“[^”\n]{1,48}”的(?:叙事|论据|支撑){1,2}(?:将|会)被削弱'
    r'|无论把[^，,。！？；\n]{1,36}解读为["“][^"”\n]{1,24}["”](?=还是["“][^"”\n]{1,24}["”][，,]都属于超出材料的推断)'
    r'|(?:解释|推断)而非事实的是(?:乐观方|高弹性方)“[^”\n]{1,48}”'
)
_QUOTE_MARKS = str.maketrans({char: '"' for char in "“”‘’'"})


def contains_quote(source: str, quote: str) -> bool:
    """容忍引文内部的引号排版差异，文字、数字和角色来源仍须一致。"""
    return bool(quote.strip()) and quote.strip().translate(_QUOTE_MARKS) in source.translate(_QUOTE_MARKS)


def content_issues(text: str) -> list[str]:
    """只返回需要阻止交付的直接操作建议。"""
    if _DIRECT_ADVICE.search(re.sub(r"[ \t*]", "", text)):
        return ["风险情景包含直接操作建议"]
    return []


def quality_warnings(text: str) -> list[str]:
    """语义推断可能来自转述或反驳，仅供复核，不参与重试和发言调度。"""
    for paragraph in re.split(r"\n\s*\n", text):
        if "现金流" not in paragraph or "净利润" not in paragraph:
            continue
        plain = _CHALLENGED_QUOTE.sub("", re.sub(r"[ \t*]", "", paragraph))
        plain = _ATTRIBUTED_CLAIM.sub("", plain)
        if re.search(r"仅凭[^，。！？；\n]{1,20}(?:不能|无法|不足以)判断盈利质量", plain):
            plain = _DISPUTED_QUOTE.sub("", _HYPOTHESIS.sub("", plain))
        clauses = re.split(r"[，。！？；\n]", plain)
        if any(_QUALITY_CLAIM.search(c) and not re.search(
            r"不能|不足以|无法|不代表|并不|不意味着|未必|是否|尚难", c
        ) for c in clauses):
            return ["单期现金流与利润比较不足以确认盈利质量或回款效率"]
    return []


def _issues(text: str, headings: tuple[str, ...]) -> list[str]:
    if not text.strip():
        return ["风险情景正文为空"]
    issues = []
    sections = re.split(r"(?m)^##[ \t]+(.+?)[ \t]*\r?$", text)
    if tuple(sections[1::2]) != headings or not all(s.strip() for s in sections[2::2]):
        issues.append("风险情景须按模板提供四段非空正文")
    issues.extend(content_issues(text))
    return issues


def write_risk_opinion(
    model: Any, request: RiskHandoff, system: str, user: str, headings: tuple[str, ...],
    *, recover: bool = False, check_role: Callable[[str], list[str]] | None = None,
) -> tuple[str, MarketReportAttempt]:
    """校验结构、引用和可核实的证据，交付时另记语义告警。"""
    def check(text: str) -> list[str]:
        # 原版接收模型正文，不以章节或语义评分结果决定能否继续辩论。
        return ["风险情景正文为空"] if not text.strip() else []

    report, attempts = write_report(
        model, [SystemMessage(content=system)], user,
        check_layout=check, recover=recover,
        retry_instruction=(
            "完整保留要求的章节。引用必须来自本轮材料中对应角色的原文。"
            "只陈述材料支持的事实，区分已公告事项和已发生事项。"
            "省略机构预测价格及其相关用语，只讨论研报依据和假设。"
        ),
    )
    if attempts[-1].issues:
        raise ReportDraftError(attempts)
    report, peer_repaired = repair_peer_coverage_text(report, request.materials.metric_scope)
    attempt = risk_attempt(attempts, report)
    warnings = _issues(report, headings) + request.materials.checks.issues(report)
    if peer_repaired:
        warnings.append("同业对比覆盖表述已按确定性指标口径修正")
    if check_role:
        warnings.extend(check_role(report))
    attempt = attempt.model_copy(update={"issues": list(dict.fromkeys((*attempt.issues, *warnings)))})
    return report.strip(), attempt


def risk_attempt(attempts: list[MarketReportAttempt], report: str = "") -> MarketReportAttempt:
    """保留最终调用和此前各次用量，未知用量沿用空字典。"""
    issues = list(attempts[-1].issues)
    if match := _TRADE.search(re.sub(r"[ \t*]", "", report)):
        issues.append(f"风险观点含交易或价格用语「{match.group()}」，请结合上下文核对。")
    issues.extend(quality_warnings(report))
    return attempts[-1].model_copy(update={
        "issues": list(dict.fromkeys(issues)),
        "retry_history": [attempt.model_dump(exclude={"retry_history"}) for attempt in attempts[:-1]],
    })
