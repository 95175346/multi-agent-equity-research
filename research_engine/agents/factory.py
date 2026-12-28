"""按研究 Agent 注册定义创建角色实例。"""

from collections.abc import Mapping
from typing import Any

from .registry import ResearchAgentRegistry


class ResearchAgentFactory:
    """只创建 Agent 实例；不负责节点包装或 LangGraph 连线。"""

    def __init__(self, registry: ResearchAgentRegistry) -> None:
        self._registry = registry

    def create(
        self,
        agent_id: str,
        model: Any,
        *,
        dependencies: Mapping[str, Any] | None = None,
    ) -> Any:
        definition = self._registry.get(agent_id)
        resolved_dependencies = dict(dependencies or {})
        resolved_dependencies["agent_definition"] = definition
        return definition.builder(model, resolved_dependencies)
