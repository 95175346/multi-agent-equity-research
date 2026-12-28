"""进程内工具绑定与通用的绑定查询接口。"""

from collections.abc import Mapping
from typing import Protocol


class ResearchToolBindings:
    """按 Agent 标识保存进程内的工具绑定。"""

    def __init__(self, bindings: Mapping[str, list[str]]) -> None:
        self._bindings = {agent_id: list(tool_ids) for agent_id, tool_ids in bindings.items()}

    def get_tool_ids(self, agent_id: str) -> list[str]:
        tool_ids = self._bindings.get(agent_id, [])
        if len(tool_ids) != len(set(tool_ids)):
            raise ValueError(f"Agent {agent_id} 有重复的工具绑定")
        return list(tool_ids)


class ToolBindings(Protocol):
    def get_tool_ids(self, agent_id: str) -> list[str]: ...
