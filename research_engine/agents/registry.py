"""研究 Agent 的角色元数据注册表。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


AgentBuilder = Callable[[Any, Mapping[str, Any]], Any]


@dataclass(frozen=True)
class AgentDefinition:
    """声明一个角色的装配与执行契约。"""

    agent_id: str
    stage: str
    role_type: str
    input_schema: type
    output_schema: type
    prompt_snapshot_id: str
    execution_strategy: str
    tool_ids: tuple[str, ...]
    tool_policy: Mapping[str, Any]
    required: bool
    user_selectable: bool
    builder: AgentBuilder
    node_adapter: Any | None = None


class ResearchAgentRegistry:
    """只登记研究链的 Agent 定义，不读取原版注册表或数据库。"""

    def __init__(self, definitions: tuple[AgentDefinition, ...] = ()) -> None:
        self._definitions: dict[str, AgentDefinition] = {}
        for definition in definitions:
            self.register(definition)

    def register(self, definition: AgentDefinition) -> None:
        if definition.agent_id in self._definitions:
            raise ValueError(f"研究 Agent 重复注册：{definition.agent_id}")
        if definition.user_selectable and definition.stage != "parallel_evidence":
            raise ValueError("只有并行取证阶段的 Agent 可以声明为前端可选")
        if definition.user_selectable and definition.node_adapter is None:
            raise ValueError("可选 Agent 必须注册工作流节点适配器")
        if definition.node_adapter is not None:
            if definition.node_adapter.agent_id != definition.agent_id:
                raise ValueError("Agent 注册项与节点适配器的 agent_id 不一致")
            if definition.node_adapter.input_schema is not definition.input_schema:
                raise ValueError("Agent 注册项与节点适配器的 input_schema 不一致")
            if definition.node_adapter.output_schema is not definition.output_schema:
                raise ValueError("Agent 注册项与节点适配器的 output_schema 不一致")
        self._definitions[definition.agent_id] = definition

    def get(self, agent_id: str) -> AgentDefinition:
        try:
            return self._definitions[agent_id]
        except KeyError as exc:
            raise ValueError(f"研究 Agent 未注册：{agent_id}") from exc

    def selectable(self) -> tuple[AgentDefinition, ...]:
        return tuple(item for item in self._definitions.values() if item.user_selectable)

    def all(self) -> tuple[AgentDefinition, ...]:
        return tuple(self._definitions.values())
