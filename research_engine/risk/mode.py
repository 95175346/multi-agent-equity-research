"""第四阶段风险讨论模式：按深度默认，允许显式覆盖和环境一键回退。"""

from collections.abc import Mapping
from os import environ
from typing import Literal

RiskMode = Literal["serial", "self_debate"]
SELF_DEBATE_DEPTHS = frozenset({"深度", "全面"})


def resolve_risk_mode(
    research_depth: str,
    requested: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> RiskMode:
    """优先级与原版一致：环境开关 > 请求显式值 > 深度默认。"""
    source = environ if env is None else env
    switch = str(source.get("RISK_SELF_DEBATE", "auto")).strip().lower()
    if switch in {"on", "1", "true"}:
        return "self_debate"
    if switch in {"off", "0", "false"}:
        return "serial"
    if requested is not None:
        return "self_debate" if requested else "serial"
    return "self_debate" if research_depth in SELF_DEBATE_DEPTHS else "serial"
