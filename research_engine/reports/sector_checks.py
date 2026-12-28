"""只提示板块报告中的明显证据越界，不因文字问题中断工作流。"""

from ..schemas.sector import SectorEvidence


def check_sector_report(report: str, evidence: SectorEvidence) -> list[str]:
    checks: list[str] = []
    industry_unavailable = (
        evidence.sector_performance.status != "available"
        and evidence.peer_comparison.status != "available"
    )
    if industry_unavailable and any(term in report for term in ("如白酒", "食品饮料", "医药、消费", "所属行业为")):
        checks.append("行业归属证据不可用，但报告出现了具体行业举例或归属描述；请核对是否超出工具证据。")
    if evidence.sector_fund_flow.status != "available" and "未进入" in report and "前列" in report:
        checks.append("资金流向证据不可用，但报告对是否进入资金排名作了表述；请核对是否超出工具证据。")
    flow_evidence = evidence.sector_fund_flow.data or evidence.sector_fund_flow.reason or ""
    if "未提供个股资金流" in report and "个股资金流" not in flow_evidence:
        checks.append("工具结果没有说明个股资金流回退情况，但报告对该数据作了断言；请核对证据来源。")
    if evidence.sector_performance.status != "available" and evidence.peer_comparison.status != "available":
        if any(term in report for term in ("供需失衡", "库存积压", "原材料价格", "政策监管变化", "需求疲软", "渠道库存压力")):
            checks.append("行业表现和同行证据均不可用，但报告列出具体行业风险因素；请核对是否由工具证据支持。")
    if any(term in report for term in ("建议立即", "应优先修复", "建议在后续", "配置策略", "目标价")):
        checks.append("报告出现了操作性建议或禁用的投资表达；请核对研究口径要求。")
    return checks
