"""工具绑定校验、执行和结果序列化的共用入口。"""

from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any

from .registry import ResearchToolRegistry
from .serialization import serialize_tool_result


@dataclass(frozen=True)
class ToolExecutionResult:
    tool_id: str
    value: Any
    content: str


class ToolExecutionError(RuntimeError):
    def __init__(self, tool_id: str, summary: str) -> None:
        super().__init__(summary)
        self.tool_id = tool_id


def execute_bound_tool(
    registry: ResearchToolRegistry,
    *,
    tool_id: str,
    arguments: Mapping[str, Any],
    allowed_tool_ids: tuple[str, ...] | list[str],
) -> ToolExecutionResult:
    """只允许 Agent 的有效绑定执行工具，并统一校验参数和结果。"""

    if tool_id not in allowed_tool_ids:
        raise ToolExecutionError(tool_id, f"工具 {tool_id or '<empty>'} 未绑定给当前 Agent")
    if not isinstance(arguments, Mapping):
        raise ToolExecutionError(tool_id, "工具参数必须是对象")
    try:
        value = registry.get(tool_id).invoke(arguments)
        content = serialize_tool_result(value)
        if not content.strip():
            raise ValueError("工具没有返回有效内容")
        return ToolExecutionResult(tool_id=tool_id, value=value, content=content)
    except ToolExecutionError:
        raise
    except Exception as exc:
        raise ToolExecutionError(
            tool_id,
            f"工具执行失败（{type(exc).__name__}）",
        ) from exc
