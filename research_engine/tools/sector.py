"""板块综合取数入口：由 Agent 代码调用，不暴露为模型工具。"""

from __future__ import annotations


from datetime import timedelta

from ..data.akshare_runtime import call_akshare
from ..data.financial_evidence import number
from .ak_history import cutoff_day, dated, evidence_section
from .akshare_v8 import serialized_v8_call


def fetch_sector_report(ticker: str, trade_date: str) -> str:
    import akshare as ak

    cutoff = cutoff_day(trade_date)
    start = cutoff - timedelta(days=45)
    classification_error = ""
    try:
        groups = call_akshare(
            serialized_v8_call,
            ak.stock_industry_change_cninfo,
            symbol=ticker, start_date="19900101", end_date=cutoff.strftime("%Y%m%d"),
        )
        groups = dated(groups, "变更日期", "1990-01-01", cutoff)
        if not groups.empty:
            groups = groups[groups["证券代码"].astype(str).str.zfill(6) == ticker]
    except Exception as exc:
        groups = None
        classification_error = f"行业归属查询失败（{type(exc).__name__}）"

    def classification(standard, day):
        if groups is not None and not groups.empty:
            rows = groups[(groups["分类标准"] == standard) & (groups["变更日期"] <= day)]
            if not rows.empty:
                return rows.iloc[-1].dropna().to_dict()
        return {}

    def industry_at(day):
        profile = classification("巨潮行业分类标准", day)
        return profile.get("行业中类") or profile.get("行业大类")

    industry = industry_at(cutoff)

    def performance():
        if not industry:
            return classification_error or "未取得截至分析日的行业归属"
        errors = []
        def load_industry(loader, **kwargs):
            if loader is ak.stock_board_industry_index_ths:
                return call_akshare(serialized_v8_call, loader, **kwargs)
            return call_akshare(loader, **kwargs)

        for label, loader, column in (("同花顺", ak.stock_board_industry_index_ths, "收盘价"),
                                      ("东方财富", ak.stock_board_industry_hist_em, "收盘")):
            try:
                frame = load_industry(
                    loader, symbol=industry, start_date=start.strftime("%Y%m%d"),
                    end_date=cutoff.strftime("%Y%m%d"))
                rows = dated(frame, "日期", start, cutoff)
                if rows.empty:
                    continue
                row = rows.iloc[-1]
                close = number(row[column])
                if close is not None and industry == industry_at(row["日期"]):
                    return (f"实际数据日期：{row['日期']}，巨潮行业：{industry}。{label}同名行业指数收盘："
                            f"{close:g}，两套行业分类的成分可能不同。")
            except Exception as exc:
                errors.append(f"{label} {type(exc).__name__}")
        if errors:
            return "查询失败：" + "，".join(errors)

    def sector_flow(label, name, loader):
        rows = dated(call_akshare(loader, symbol=name), "日期", start, cutoff)
        if not rows.empty:
            row = rows.iloc[-1]
            flow = number(row["主力净流入-净额"])
            if flow is not None:
                return f"{label} {name} 实际数据日期：{row['日期']}，主力净流入 {flow:g} 元"
        return None

    def flows():
        lines = []
        problems = []
        if industry:
            try:
                value = sector_flow("同名行业板块", industry, ak.stock_sector_fund_flow_hist)
                if value:
                    lines.append(value)
            except Exception as exc:
                problems.append(f"行业资金流接口 {type(exc).__name__}")
        try:
            prefix = "SH" if ticker.startswith("6") else "BJ" if ticker.startswith(("4", "8", "92")) else "SZ"
            keys = dated(call_akshare(ak.stock_hot_keyword_em, symbol=prefix + ticker), "时间", start, cutoff)
            if not keys.empty:
                names = keys.loc[keys["时间"] == keys["时间"].max(), "概念名称"].dropna().unique()
                for name in names[:3]:
                    value = sector_flow("个股热词关联概念", name, ak.stock_concept_fund_flow_hist)
                    if value:
                        lines.append(value)
        except Exception as exc:
            problems.append(f"概念资金流接口 {type(exc).__name__}")
        coverage = "资金流仅覆盖查到的关联板块样本，不能据此判断全市场轮动排名。"
        if lines:
            return "\n".join(lines + problems + [coverage])
        if classification_error:
            problems.append(classification_error)
        return ("查询失败：" + "，".join(problems) + "。窗内无可核实的行业或概念资金流。"
                if problems else "未取得窗内行业或概念资金流")

    def peers():
        # 先确定个股估值的真实交易日，再取同日、同分类的行业中位数。
        values = dated(call_akshare(ak.stock_value_em, symbol=ticker), "数据日期", start, cutoff)
        if values.empty:
            return None
        latest = values.iloc[-1]
        day = latest["数据日期"]
        stats = dated(
            call_akshare(serialized_v8_call, ak.stock_industry_pe_ratio_cninfo, date=day.strftime("%Y%m%d")),
            "变动日期", day, day)
        for _, row in stats.iterrows():
            profile = classification(row["行业分类"], day)
            if profile.get("行业编码") == row["行业编码"]:
                pe = number(latest["PE(静)"])
                median = number(row["静态市盈率-中位数"])
                if pe is not None and median is not None:
                    return (f"实际数据日期：{day}，个股静态市盈率 {pe:g} 倍，"
                            f"{row['行业名称']}（{row['行业分类']}）静态市盈率中位数 {median:g} 倍。")
        return classification_error or "未取得同日同分类的同行估值"

    return "\n\n".join((f"板块分析师综合报告\n目标股票：{ticker}，请求分析日期：{trade_date}，来源：AKShare",
                         evidence_section("板块表现分析报告", performance),
                         evidence_section("板块资金流向与轮动分析", flows),
                         evidence_section("同业对比分析报告", peers)))


def demo_sector_report(ticker: str, trade_date: str) -> str:
    """返回离线演示数据；不连接行业数据服务，也不模拟模型工具调用。"""

    return "\n\n".join((
        "板块分析师综合报告",
        f"目标股票：{ticker}；请求分析日期：{trade_date}",
        "板块表现分析报告\n演示数据：所属行业和近期板块表现未提供。",
        "板块资金流向与轮动分析\n演示数据：板块资金和轮动数据未提供。",
        "同业对比分析报告\n演示数据：同行估值及表现数据未提供。",
        "固定样例仅用于验证 Agent 成稿，不代表真实行业数据。",
    ))
