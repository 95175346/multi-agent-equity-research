"""仅用于固定样例的确定性报告生成器。"""

from ..schemas.fundamentals import FundamentalsEvidence


def render_sample_report(tool_text: str) -> str:
    evidence = FundamentalsEvidence.model_validate_json(tool_text)
    metrics = evidence.financial_snapshot.data
    company = evidence.company.data
    roe = metrics["roe"].value
    debt = metrics["debt_to_assets"].value
    return f"""# {company.name}（{evidence.symbol}）基本面研究报告（固定样例）

## 核心观察

请求日为 {evidence.requested_date}。ROE 为 {roe:g}%，资产负债率为 {debt:g}%，报告期未明。估值数据未获取。

## 公司概况

- 公司名称：{company.name}
- 行业：{company.industry}
- 上市市场：{company.board}

## 财务与经营信号

### 财务健康度与资本结构

资产负债率为 {debt:g}%，支持负债占比较低的初步观察。短期偿债能力仍待验证。

### 盈利能力

ROE 为 {roe:g}%，报告期未明。盈利结构和 ROE 的驱动因素仍待验证。

### 经营质量与现金流匹配

{evidence.cash_flow.reason}。经营现金流与利润的匹配程度无法验证。

### 成长性与稳定性

{evidence.quarterly_statement.reason}，无法判断季度经营变化。

## 估值背景

### 绝对估值

{evidence.valuation_snapshot.reason}。

### 相对估值

{evidence.peer_comparison.reason}，相对估值仍待验证。

### 历史分位

{evidence.historical_valuation.reason}。{evidence.valuation_cutoff_date} 为查询截止日，实际估值日期未知。

### 市场已计入的预期

估值和盈利趋势的证据不足，市场已计入的预期无法判断。

## 机会与风险平衡

### 可验证的积极因素

- 现有快照显示较高 ROE 和较低负债占比。

### 主要不确定性

- 财报期、利润结构、现金流和估值仍待核实。

### 平衡判断

已有快照支持有限的初步观察，财务质量与估值仍需补充证据。

## 对整体研究结论的影响

两项财务读数提供有限的正面线索，整体影响为中性、待验证。

## 总结

关注后续可核实的财报期、盈利、现金流和估值数据。"""
