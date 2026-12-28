"""基本面报告的章节、小节和正文检查。"""

from xml.etree.ElementTree import Element

from ..prompts.fundamentals import FUNDAMENTALS_HEADINGS, OPPORTUNITY_HEADINGS, report_sections
from .markdown import block_text, check_headings, parse_report_blocks, split_sections


def check_fundamentals_report_layout(report: str) -> list[str]:
    if not report.strip():
        return ["报告正文为空"]

    _, sections = split_sections(parse_report_blocks(report), "h2")
    issues = check_headings(sections, FUNDAMENTALS_HEADINGS, "章节")
    sections_by_name = dict(sections)
    for heading, expected in report_sections():
        if heading not in sections_by_name:
            continue
        intro, subsections = split_sections(sections_by_name[heading], "h3")
        if expected:
            issues.extend(check_headings(subsections, expected, f"{heading}小节"))
        else:
            if subsections:
                issues.append(f"章节包含多余的小节：{heading}")
            if not _has_body(intro):
                issues.append(f"章节正文为空：{heading}")
        for subheading, blocks in subsections:
            if not _has_body(blocks):
                issues.append(f"小节正文为空：{subheading}")
            elif subheading in OPPORTUNITY_HEADINGS[:2] and not any(
                block.tag in {"ul", "ol"} and block_text(block) for block in blocks
            ):
                issues.append(f"小节缺少列表：{subheading}")
    return issues


def _has_body(blocks: list[Element]) -> bool:
    return any(block.tag in {"p", "ul", "ol", "table"} and block_text(block) for block in blocks)
