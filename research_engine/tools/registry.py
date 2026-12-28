"""按唯一标识查找可执行的研究工具。"""

from .base import ResearchTool


class ResearchToolRegistry:
    """仅持有研究版工具，不访问原项目 ToolRegistry。"""

    def __init__(self, tools: list[ResearchTool]) -> None:
        self._tools = {tool.tool_id: tool for tool in tools}
        if len(self._tools) != len(tools):
            raise ValueError("研究工具列表中存在重复 tool_id")

    def get(self, tool_id: str) -> ResearchTool:
        try:
            return self._tools[tool_id]
        except KeyError as exc:
            raise ValueError(f"研究工具未注册：{tool_id}") from exc
