"""社交情绪报告的证据边界提示，只生成警示，不拒收报告。"""

from ..schemas.social import SocialEvidence


def check_social_report(report: str, evidence: SocialEvidence) -> list[str]:
    issues: list[str] = []
    if evidence.status != "available" or not evidence.data:
        return issues
    source_text = evidence.data
    fallback = any(marker in source_text for marker in ("新闻情绪分析（备用数据源）", "新闻回退情绪摘要"))
    if fallback:
        if "新闻" not in report or not any(word in report for word in ("回退", "备用数据源", "新闻标题")):
            issues.append("证据边界：工具返回新闻回退情绪摘要，报告未明确区分新闻情绪与真实社交媒体情绪")
        if "统一新闻源" in report or "同一新闻源" in report:
            issues.append("证据边界：工具未返回来源平台汇总，报告对新闻来源一致性的表述无法核实")
        if any(phrase in report for phrase in ("市场形成共识", "广泛传播", "引发广泛讨论", "投资者普遍", "投资者信心增强")):
            issues.append("证据边界：工具未提供社交平台讨论或互动数据，报告中的传播范围或投资者反应表述无法核实")
        if any(phrase in report for phrase in ("投资者对估值合理性", "提升投资者对", "投资者接受度")):
            issues.append("证据边界：工具未提供投资者观点调查或估值评价，报告中的投资者认知表述无法核实")
        if any(phrase in report for phrase in ("少数高影响力新闻", "高影响力消息", "高影响力新闻")):
            issues.append("证据边界：工具未提供高影响力消息或传播量指标，报告不应把新闻描述为高影响力")
        if any(phrase in report for phrase in ("官方公告", "财经媒体转载")) and not any(
            marker in source_text for marker in ("官方公告", "来源:", "来源：")
        ):
            issues.append("证据边界：工具未提供可核实的新闻来源标签，报告中的来源类型归纳无法验证")
    return list(dict.fromkeys(issues))
