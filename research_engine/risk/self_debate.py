"""一次模型响应解析成三视角定稿。结构不完整或重复时不生成角色正文。"""

from dataclasses import dataclass
import re

from ..reports.writer import ReportDraftError


LABELS = ("高弹性情景观点", "防御情景观点", "基准情景观点")
_HEADING = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]*)?(?:\*\*)?[【\[]?[ \t]*"
    r"(高弹性情景观点|防御情景观点|基准情景观点)"
    r"[ \t]*[】\]]?(?:\*\*)?[ \t]*[:：]?[ \t]*",
    re.MULTILINE,
)


class SelfDebateParseError(ValueError):
    """只描述结构问题，不把未通过检查的正文包装成有效观点。"""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("；".join(self.issues))


class SelfDebateRejected(ReportDraftError):
    """单节点响应被拒绝交付，供调度指标标记降级。"""


@dataclass(frozen=True)
class SelfDebateOpinions:
    risky_opinion: str
    safe_opinion: str
    neutral_opinion: str


def _normalize(text: str) -> str:
    return re.sub(r"[\s*_`#]+", "", text)


def parse_self_debate_response(text: str) -> SelfDebateOpinions:
    """支持独占一行或同行正文的固定标记，按高弹性、防御、基准顺序校验。"""
    matches = list(_HEADING.finditer(text))
    if not matches:
        raise SelfDebateParseError(["缺少三个视角的固定标记行"])
    issues: list[str] = []
    if text[:matches[0].start()].strip():
        issues.append("第一个视角标记前存在无法归属的正文")
    labels = [match.group(1) for match in matches]
    duplicates = [label for label in LABELS if labels.count(label) > 1]
    missing = [label for label in LABELS if label not in labels]
    if duplicates:
        issues.append("存在重复视角标记：" + "、".join(duplicates))
    if missing:
        issues.append("缺少视角小节：" + "、".join(missing))
    if not duplicates and not missing and tuple(labels) != LABELS:
        issues.append("三个视角须按高弹性、防御、基准顺序输出")
    if duplicates or missing or tuple(labels) != LABELS:
        raise SelfDebateParseError(issues)
    sections = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        content = text[match.end():end].strip()
        if not content:
            issues.append(f"{match.group(1)}小节为空")
        sections.append(content)
    if issues:
        raise SelfDebateParseError(issues)
    if len({_normalize(section) for section in sections}) < len(LABELS):
        raise SelfDebateParseError(["三个视角正文重复，不能视为独立定稿"])
    return SelfDebateOpinions(*sections)


def check_self_debate_response(text: str) -> list[str]:
    try:
        parse_self_debate_response(text)
    except SelfDebateParseError as exc:
        return exc.issues
    return []
