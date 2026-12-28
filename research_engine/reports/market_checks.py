"""市场报告的排版和证据一致性检查。"""

import re
from xml.etree.ElementTree import Element

from ..prompts.market import (
    MARKET_REPORT_HEADINGS,
    MARKET_REPORT_INDICATOR_HEADINGS,
    MARKET_REPORT_SUMMARY_LABELS,
    MARKET_REPORT_TREND_HEADINGS,
    MARKET_REPORT_CLOSING,
)
from .markdown import block_text, check_headings, parse_report_blocks, split_sections


_NUMBER = r"(?<![\d,.])(\d+(?:,\d{3})*(?:\.\d+)?)(?![\d,.])"


def _canonical_heading(name: str) -> str:
    """Normalize optional section numbering before comparing headings."""
    normalized = re.sub(r"\s+", "", name or "")
    return re.sub(
        r"^(?:(?:\d+(?:\.\d+)*|[一二三四五六七八九十百千万]+)[.)、．:：])",
        "",
        normalized,
    )


def _has_data_and_explanation(blocks: list[Element]) -> bool:
    has_data = False
    for block in blocks:
        if block.tag == "table":
            has_data |= any(block_text(cell) for cell in block.findall("tbody/tr/td"))
        elif block.tag in {"ul", "ol"}:
            has_data |= any(block_text(item) for item in block.findall("li"))
        elif has_data and block.tag == "p" and block_text(block):
            return True
    return False


def _has_section_body(blocks: list[Element]) -> bool:
    return any(
        block_text(block) and block_text(block) != MARKET_REPORT_CLOSING
        for block in blocks
        if block.tag not in {"h3", "h4", "h5", "h6"}
    )


def check_report_completeness(report: str) -> list[str]:
    """检查报告章节和各章节中的 Markdown 内容结构。"""
    if not report.strip():
        return ["报告正文为空"]

    body = report
    issues = []
    intro, sections = split_sections(parse_report_blocks(body), "h2")
    # The original analyst prompt requires the actual data date in the body,
    # but does not require a particular title level or a blockquote intro.
    issues.extend(check_headings(sections, MARKET_REPORT_HEADINGS, "章节"))
    for name, blocks in sections:
        canonical_name = _canonical_heading(name)
        if not _has_section_body(blocks):
            issues.append(f"章节正文为空：{name}")
            continue
        if canonical_name == _canonical_heading(MARKET_REPORT_HEADINGS[0]) and not any(
            block.tag == "table" and len(block.findall("thead/tr/th")) == 2
            and any(block_text(cell) for cell in block.findall("tbody/tr/td"))
            for block in blocks
        ):
            issues.append("股票基本信息缺少两列数据表格")
        elif canonical_name in {
            _canonical_heading(MARKET_REPORT_HEADINGS[1]),
            _canonical_heading(MARKET_REPORT_HEADINGS[2]),
        }:
            issues.extend(_check_analysis_sections(name, blocks))
        elif canonical_name == _canonical_heading(MARKET_REPORT_HEADINGS[3]):
            items = (
                block_text(item).lstrip("*_")
                for block in blocks
                if block.tag == "ul"
                for item in block.findall("li")
            )
            labels = tuple(
                label
                for item in items
                for label in MARKET_REPORT_SUMMARY_LABELS
                if item.startswith(label)
            )
            if labels != MARKET_REPORT_SUMMARY_LABELS:
                issues.append("综合评估须依次用列表说明偏强证据、偏弱证据和主要冲突点")
        elif canonical_name == _canonical_heading(MARKET_REPORT_HEADINGS[4]) and not any(
            block.tag == "p" and block_text(block) for block in blocks
        ):
            issues.append("对整体研究结论的影响须使用说明段落")
        elif canonical_name == _canonical_heading(MARKET_REPORT_HEADINGS[5]) and not any(
            block.tag == "ol" and any(block_text(item) for item in block.findall("li")) for block in blocks
        ):
            issues.append("后续观察点缺少编号列表")
    return issues


def _check_analysis_sections(name: str, blocks: list[Element]) -> list[str]:
    _, sections = split_sections(blocks, "h3")
    is_indicators = _canonical_heading(name) == _canonical_heading(MARKET_REPORT_HEADINGS[1])
    expected = MARKET_REPORT_INDICATOR_HEADINGS if is_indicators else MARKET_REPORT_TREND_HEADINGS
    issues = check_headings(sections, expected, f"{name}小节")
    canonical_expected = {_canonical_heading(heading) for heading in expected}
    for heading, content in sections:
        canonical_heading = _canonical_heading(heading)
        if canonical_heading not in canonical_expected:
            continue
        if is_indicators or canonical_heading == _canonical_heading(MARKET_REPORT_TREND_HEADINGS[-1]):
            if not _has_data_and_explanation(content):
                issues.append(f"{heading}须先列数据表格或列表，再有独立解释段")
        elif not any(block.tag == "p" and block_text(block) for block in content):
            issues.append(f"{heading}缺少说明段落")
    return issues


def check_market_report(report: str, evidence: dict) -> list[str]:
    """标记可核对的部分事实冲突，保留报告正文。"""
    warnings = []
    comparison = evidence.get("open_vs_previous_close")
    if comparison:
        opposite = {"高开": "低开", "低开": "高开"}.get(comparison["direction"])
        # 只匹配描述当日或最新交易日的正文。
        if opposite and re.search(rf"(?:当日|最新交易日)[^。\n]{{0,30}}{opposite}", report):
            warnings.append(f"正文可能写反了当日开盘方向，行情证据为{comparison['direction']}。")
    recent_low = evidence.get("recent_5_day_low")
    if recent_low:
        for price in re.findall(rf"{_NUMBER}\s*(?:元)?\s*的\s*(?:近)?[5五]\s*日最低(?:价|点)", report):
            if abs(float(price.replace(",", "")) - recent_low["price"]) > 0.005:
                warnings.append(f"正文的五日最低价与证据不符，工具计算值为 {recent_low['price']:.2f} 元。")
                break
    volume = evidence.get("volume")
    unit = evidence.get("volume_unit")
    if volume is not None and unit in {"手", "股"}:
        other_unit = "股" if unit == "手" else "手"
        for amount in re.findall(rf"{_NUMBER}\s*{other_unit}(?!份)", report):
            if float(amount.replace(",", "")) == volume:
                warnings.append(f"正文可能误标当日成交量单位，证据中的 {volume:g} 以「{unit}」计。")
                break
    actual = evidence.get("actual_data_date")
    requested = evidence.get("requested_date")
    if actual and requested and actual < requested and re.search(
        r"实际(?:数据)?日期[^。\n]{0,45}晚于(?:请求|分析)日期", report
    ):
        warnings.append(f"正文写反了日期先后，实际数据日 {actual} 早于请求日 {requested}。")
    return warnings
