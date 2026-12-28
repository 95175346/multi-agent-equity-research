"""用于离线演示研究版工具往返的确定性聊天模型替身。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from ..prompts.market import (
    MARKET_REPORT_CLOSING,
    MARKET_REPORT_HEADINGS,
    MARKET_REPORT_INDICATOR_HEADINGS,
    MARKET_REPORT_SUMMARY_LABELS,
    MARKET_REPORT_TREND_HEADINGS,
)


class _BoundScriptedToolCallingModel:
    def __init__(self, model: "ScriptedToolCallingModel", tools: Sequence[dict[str, Any]]) -> None:
        self._model = model
        self._tools = tools

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        return self._model._invoke(messages, self._tools)


class ScriptedToolCallingModel:
    """按预设先请求工具，再把工具消息整理成演示报告。"""

    def __init__(
        self, *, tool_name: str,
        tool_arguments: Mapping[str, Any] | Callable[[Sequence[Any]], Mapping[str, Any]],
        render_report: Callable[[str], str] | None = None,
    ) -> None:
        self._tool_name = tool_name
        self._tool_arguments = tool_arguments
        self._render_report = render_report

    def bind_tools(self, tools: Sequence[dict[str, Any]]):
        return _BoundScriptedToolCallingModel(self, tools)

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        return self._invoke(messages, ())

    def _invoke(
        self,
        messages: Sequence[Any],
        tools: Sequence[dict[str, Any]],
    ) -> AIMessage:
        tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
        if not tool_messages:
            available_names = {
                item.get("function", {}).get("name")
                for item in tools
                if isinstance(item, dict)
            }
            if self._tool_name not in available_names:
                raise ValueError(f"演示模型所需工具没有绑定：{self._tool_name}")
            arguments = (
                self._tool_arguments(messages)
                if callable(self._tool_arguments)
                else self._tool_arguments
            )
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": self._tool_name,
                        "args": dict(arguments),
                        "id": "scripted-market-call-1" if self._render_report is None else "scripted-fundamentals-call-1",
                        "type": "tool_call",
                    }
                ],
            )

        evidence_text = "\n".join(str(message.content) for message in tool_messages)
        if self._render_report is not None:
            return AIMessage(
                content=self._render_report(evidence_text),
                response_metadata={"finish_reason": "stop"},
            )
        indicators = "\n\n".join(
            f"### {heading}\n\n- 本组数据见工具证据。\n\n固定样例用于演示本小节的排版。"
            for heading in MARKET_REPORT_INDICATOR_HEADINGS
        )
        short, medium, volume = MARKET_REPORT_TREND_HEADINGS
        sections = (
            f"| 项目 | 内容 |\n| --- | --- |\n| 股票代码 | {self._tool_arguments['ticker']} |\n\n"
            f"**行情工具返回**\n\n{evidence_text}",
            indicators,
            f"### {short}\n\n沿用样例的短期行情。\n\n"
            f"### {medium}\n\n中期证据见工具结果。\n\n"
            f"### {volume}\n\n- 成交量见工具证据。\n\n固定样例用于演示成交量的说明段。",
            "\n".join(f"- **{label}**：此项用于演示报告结构。" for label in MARKET_REPORT_SUMMARY_LABELS),
            "本示例用于验证消息与报告的交接。",
            "1. 后续使用实际模型和行情验证。",
        )
        body = "\n\n".join(f"## {heading}\n\n{text}" for heading, text in zip(MARKET_REPORT_HEADINGS, sections))
        return AIMessage(
            content=(
                f"# 市场结构研究报告（{self._tool_arguments['ticker']}，固定样例）\n\n"
                f"> 数据说明：请求日和实际行情日见下方工具结果。\n\n{body}\n\n{MARKET_REPORT_CLOSING}"
            ),
            response_metadata={"finish_reason": "stop"},
        )


class ScriptedReportModel:
    """离线成稿替身；直接返回报告，不伪造模型工具调用。"""

    def __init__(self, report: str) -> None:
        self._report = report
        self.messages: list[Any] | None = None

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        self.messages = list(messages)
        return AIMessage(content=self._report, response_metadata={"finish_reason": "stop"})


class ScriptedNeutralModel:
    """从固定输入提取两条短引文，供离线验收检查发言归属。"""

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        content = messages[-1].content

        def excerpt(label: str) -> str:
            body = content.partition(label + "风险观点：")[2].partition("## 情景结论")[2]
            return body.strip().splitlines()[0].replace("**", "").split("。")[0]

        return AIMessage(content=(
            "## 当前最可能的基准情景\n固定样例，双方都需要后续验证。\n"
            f"高弹性原文：「{excerpt('激进')}」\n防御原文：「{excerpt('保守')}」\n"
            "## 证据权重\n执行效果尚未验证，暂不据此上修。\n"
            "## 主要约束\n缺少持续改善的证据。\n## 后续观察信号\n核对公告与后续财报。"
        ), response_metadata={"finish_reason": "stop"})


class ScriptedSafeModel:
    """离线演示也引用实际传入的开场，避免把另一份任务的固定句子当成原话。"""

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        opening = messages[-1].content.rpartition("最新激进观点：Risky Analyst: ")[2]
        conclusion = opening.partition("## 情景结论")[2].partition("## 主要支撑证据")[0]
        quote = conclusion.strip().splitlines()[0].replace("**", "").split("。")[0]
        return AIMessage(content=(
            "## 情景结论\n固定样例，改善尚待核实。\n## 主要风险\n经营改善可能延后。\n"
            f"## 最脆弱的假设\n高弹性原文：「{quote}」。若经营数据未改善，上修依据将被削弱。\n"
            "## 优先验证的公开信号\n核对正式公告和后续经营数据。"
        ), response_metadata={"finish_reason": "stop"})

class ScriptedSelfDebateModel:
    """单节点离线样例。一次响应提供三个互不相同的定稿视角。"""

    def invoke(self, messages: Sequence[Any]) -> AIMessage:
        return AIMessage(content=(
            "【高弹性情景观点】\n固定样例：只有后续经营数据可验证地改善，才具备上修条件。\n"
            "【防御情景观点】\n固定样例：若改善无法持续，当前判断需要转弱。\n"
            "【基准情景观点】\n固定样例：现有材料尚不足以确认方向，维持中性并等待验证。"
        ), response_metadata={"finish_reason": "stop"})
