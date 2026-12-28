"""按阶段顺序聚合已核准的正文，不从工作流任意字段猜测报告。"""

from collections.abc import Mapping


BROKER_REPORT_RULE = (
    "转述券商研报时，只概括机构观点、论据和局限，省略评级原话、目标价字样、预测价位和潜在涨跌幅。"
    "需要原文引证时，选取不含这些内容的连续原句。"
)


# 常规与扩展分析师共用聚合入口，只展示本次实际交付的报告。
ANALYST_LABELS = {
    "index_report": "宏观大盘分析",
    "sector_report": "行业板块分析",
    "market_report": "技术分析",
    "chip_report": "筹码分布分析 v2",
    "sentiment_report": "舆情分析",
    "news_report": "新闻分析",
    "fundamentals_report": "基本面分析",
    "valuation_report": "多维度估值分析助手",
}
RESEARCH_LABELS = {
    "bull_report": "乐观情景研究 v2",
    "bear_report": "审慎情景研究 v2",
}


def aggregate_stage_reports(reports: Mapping[str, str], labels: Mapping[str, str]) -> str:
    """只按清单顺序输出非空报告，避免并行完成顺序改变模型上下文。"""
    sections = []
    for field, label in labels.items():
        content = reports.get(field, "").strip()
        if content:
            sections.append(f"### 【{label}】\n\n{content}")
    return "\n\n---\n\n".join(sections)
