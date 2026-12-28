"""Markdown 解析及章节检查的共享函数。"""

from xml.etree.ElementTree import Element
import re

from markdown import Markdown


def block_text(block: Element) -> str:
    return "".join(block.itertext()).strip()


def split_sections(
    blocks: list[Element], heading_tag: str
) -> tuple[list[Element], list[tuple[str, list[Element]]]]:
    intro: list[Element] = []
    sections: list[tuple[str, list[Element]]] = []
    current = intro
    for block in blocks:
        if block.tag == heading_tag:
            current = []
            sections.append((block_text(block), current))
        else:
            current.append(block)
    return intro, sections


def check_headings(
    sections: list[tuple[str, list[Element]]], expected: tuple[str, ...], label: str
) -> list[str]:
    def canonical(name: str) -> str:
        normalized = re.sub(r"\s+", "", name or "")
        return re.sub(
            r"^(?:(?:\d+(?:\.\d+)*|[一二三四五六七八九十百千万]+)[.)、．:：])",
            "",
            normalized,
        )

    names = tuple(canonical(name) for name, _ in sections)
    canonical_expected = tuple(canonical(name) for name in expected)
    matches = lambda actual, wanted: actual == wanted or actual.startswith(wanted)
    if len(names) == len(canonical_expected) and all(
        matches(actual, wanted) for actual, wanted in zip(names, canonical_expected)
    ):
        return []
    missing = [
        name for name, normalized in zip(expected, canonical_expected)
        if not any(matches(actual, normalized) for actual in names)
    ]
    if missing:
        return [f"缺少{label}：" + "、".join(missing)]
    return [f"{label}标题重复、多余或顺序不正确"]


def parse_report_blocks(body: str) -> list[Element]:
    markdown = Markdown(extensions=["tables", "fenced_code"])
    lines = body.splitlines()
    for preprocessor in markdown.preprocessors:
        lines = preprocessor.run(lines)
    return list(markdown.parser.parseDocument(lines).getroot())
