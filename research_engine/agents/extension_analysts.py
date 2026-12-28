"""The two workflow extensions use their own prompt snapshots and tool contracts."""

import json
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, TypeAdapter

from ..data.company import company_name
from ..prompts.template_snapshot import COMPLIANCE_GUARD, build_snapshot_prompts
from ..reports.writer import (
    _check_response,
    _is_unusable_response,
    _text_content,
    write_report,
)
from ..schemas.common import MarketReportAttempt, ToolCallRecord
from ..tools.extension_analysts import (
    CHIP_TOOL,
    DCF_TOOL,
    PEER_TOOL,
    build_extension_tools,
    dcf_display_amounts,
)
from .tool_loop import ToolCallOutcome, run_model_tool_loop


class ExtensionOutput(BaseModel):
    report: str = Field(min_length=1)
    evidence: dict[str, Any]
    tool_call_records: list[ToolCallRecord]
    report_attempts: list[MarketReportAttempt]


SNAPSHOTS = {"chip": "chip_distribution_analyst_v2", "valuation": "valuation_analyst_v1"}


def analysis_prompt(role, symbol, day):
    if role == "chip":
        return (
            f"基于筹码分布工具返回的真实数据，生成 {symbol} 在 {day} 的筹码分布分析报告。\n"
            "只能使用 ToolMessage 中实际返回的数据，不得使用模型知识判断日期是否存在。"
            "工具失败时说明筹码分布数据暂不可用并引用失败原因，禁止补写指标。"
            "工具成功时，围绕获利比例、平均成本、90%/70%筹码区间、集中度、支撑压力关系进行分析。"
            "缺少现价时标明无法比较。使用中文 Markdown 输出。"
        )
    return (
        "工具调用已完成。严格禁止再次调用工具。基于上述工具返回的真实数据，"
        "按照之前的分析要求和输出格式，直接撰写完整的中文分析报告。"
        "分别标明 pe（静态市盈率）和 pe_ttm（滚动市盈率），同业静态均值只与静态值比较。"
        "DCF 摘要和正文中的总额逐项照录 amounts_display 的金额和单位，区分基准、乐观和悲观。"
        "明细中以 _cny 结尾的字段保留原始元值，禁止自行换算。每股价值按元/股引用。"
        "说明未取得的材料和原因，不返回 tool_calls 或取数计划。"
    )


def chip_message(symbol, result):
    values = result["data"]
    lines = [f"## 筹码分布分析 - {symbol} ({result['date']})", "**数据来源**: AKShare"]
    if "获利比例(%)" in values:
        lines.append(f"- **获利比例**: {values['获利比例(%)']:.1f}%（当前价格下持有浮盈的筹码占比）")
    if "平均成本(元)" in values:
        lines.append(f"- **平均成本**: {values['平均成本(元)']:.2f} 元")
    lines.extend(["| 区间 | 成本下限 | 成本上限 | 集中度 |", "|---|---|---|---|"])
    for pct in (90, 70):
        low = values.get(f"{pct}成本-低(元)")
        high = values.get(f"{pct}成本-高(元)")
        concentration = values.get(f"{pct}集中度(%)")
        lower = f"{low:.2f} 元" if low is not None else "缺失"
        upper = f"{high:.2f} 元" if high is not None else "缺失"
        ratio = f"{concentration / 100:.4f}" if concentration is not None else "缺失"
        lines.append(f"| {pct}%筹码 | {lower} | {upper} | {ratio} |")
    lines.append("获利比例越高，潜在兑现压力越大。集中度数值越低，筹码越集中。")
    return "\n".join(lines)


def peer_message(symbol, result):
    """Present cross-sectional comparisons separately from the stock's own history."""
    lines = [
        f"## 同业对比分析报告 - {symbol} ({result['date']})",
        f"行业：{result['industry']}，数据来源：{result['source']}",
    ]
    if "target_static_pe" in result:
        lines.extend(
            [
                f"个股静态 PE：{result['target_static_pe']}",
                f"行业静态 PE 中位数：{result['industry_static_pe_median']}",
                f"行业静态 PE 算术平均数：{result['industry_static_pe_mean']}",
                f"纳入计算公司数量：{result['sample_count']}",
                f"同口径对比：{result['target_position']}",
                "本次仅有静态 PE，同行滚动 PE、PB、PS 及市值排名缺失。",
            ]
        )
    else:
        target = result["target"]
        lines.extend(
            [
                result["universe"],
                f"目标股票市值排名：{result['market_cap_rank']}/{result['count']}",
                f"目标股票 PE(TTM)：{target['pe_ttm']}，PB：{target['pb']}，换手率(%)：{target['turnover_rate_pct']}",
                "| 股票 | 名称 | 市值(亿元) | PE(TTM) | PB |",
                "|---|---|---|---|---|",
            ]
        )
        for row in result["top"]:
            lines.append(
                f"| {row['symbol']} | {row['name']} | {row['total_mv_亿元']} | {row['pe_ttm']} | {row['pb']} |"
            )
        for key, stats in result["statistics"].items():
            lines.append(
                f"{key} 中位数：{stats['median']}，均值：{stats['mean']}，"
                f"有效样本：{stats['sample_count']}，目标股票：{stats.get('target_position', '无法比较')}"
            )
    return "\n".join(lines)


class ExtensionAnalyst:
    def __init__(self, role, model, database, *, demo):
        self.role = role
        self.model = model
        self.database = database
        self.demo = demo

    def __call__(self, request):
        tools = {
            tool.tool_id: tool
            for tool in build_extension_tools(self.role, self.database, request, demo=self.demo)
        }
        company = company_name(self.database, request.symbol)
        day = request.requested_date.isoformat()
        variables = dict(
            ticker=request.symbol,
            company_name=company,
            analysis_date=day,
            market_name="中国A股",
            tool_names="、".join(tools),
        )
        system, user = build_snapshot_prompts(SNAPSHOTS[self.role] + ".json", variables)
        if self.role == "chip":
            system += COMPLIANCE_GUARD
        else:
            user += f"\n\n本次任务输入\n股票代码：{request.symbol}，分析日期：{day}，市场：中国A股。"
        user += "\n仅使用截止日内的 AKShare 工具证据。"
        evidence = {"symbol": request.symbol, "requested_date": day, "results": []}

        def execute(call):
            name, args = call["name"], call["args"]
            try:
                result = TypeAdapter(Any).dump_python(tools[name].invoke(args), mode="json")
                # 回放早期工具记录时，同样从元值生成带单位的金额。
                if name == DCF_TOOL and result.get("status") == "available" and "amounts_display" not in result:
                    result["amounts_display"] = dcf_display_amounts(result)
            except Exception as exc:
                result = {"status": "error", "reason": f"工具调用失败（{type(exc).__name__}）"}
            evidence["results"].append({"tool": name, "result": result})
            available = result.get("status") == "available"
            if name == CHIP_TOOL and available:
                content = chip_message(request.symbol, result)
            elif name == PEER_TOOL and available:
                content = peer_message(request.symbol, result)
            else:
                content = json.dumps(result, ensure_ascii=False)
            record = ToolCallRecord(
                tool_name=name,
                arguments=args,
                success=available,
                evidence=result,
                result_preview=content[:240],
                error=None if available else result.get("reason"),
            )
            return ToolCallOutcome(record, content)

        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        result = run_model_tool_loop(
            agent_id=f"research_{self.role}_analyst",
            task_id=None,
            model_with_tools=self.model.bind_tools([tool.model_schema() for tool in tools.values()]),
            messages=messages,
            allowed_tool_ids=list(tools),
            max_rounds=1,
            execute_call=execute,
            should_stop=lambda _: True,
            no_tool_call_error=lambda _: "扩展分析师未调用证据工具",
            exhausted_error=lambda _: "超出工具轮次",
            allow_direct_response=True,
        )
        attempts = []
        last = result.messages[-1]
        if not result.records and _text_content(last.content).strip() and not _is_unusable_response(last):
            report = _text_content(last.content)
            attempts = [_check_response(last, [])]
            evidence["warning"] = "模型直接返回正文，未调用取数工具"
        elif not any(item.success for item in result.records):
            label = "筹码" if self.role == "chip" else "估值"
            reasons = (
                "；".join(dict.fromkeys(r.error for r in result.records if r.error))
                or "模型未返回有效工具请求"
            )
            title = "筹码分布数据暂不可用" if self.role == "chip" else "估值数据暂不可用"
            report = f"## {company}（{request.symbol}）{label}分析\n\n截至 {day}，{title}。{reasons}。"
        else:
            report, attempts = write_report(
                self.model,
                result.messages,
                analysis_prompt(self.role, request.symbol, day),
                check_layout=lambda _: [],
                retry_instruction="只返回中文报告正文，禁止再次请求工具。",
                recover=True,
            )
        return ExtensionOutput(
            report=report, evidence=evidence, tool_call_records=result.records, report_attempts=attempts
        )
