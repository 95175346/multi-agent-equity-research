"""工具的参数定义与经过参数校验的 Python 执行入口。"""

from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel


class ResearchTool:
    """一个由研究版 Agent 自己登记和执行的工具。"""

    def __init__(
        self,
        *,
        tool_id: str,
        description: str,
        arguments_model: type[BaseModel],
        function: Callable[..., Any],
    ) -> None:
        self.tool_id = tool_id
        self.description = description
        self.arguments_model = arguments_model
        self.function = function

    def model_schema(self) -> dict[str, Any]:
        parameter_schema = self.arguments_model.model_json_schema()
        parameter_schema.pop("title", None)
        parameter_schema["additionalProperties"] = False
        return {
            "type": "function",
            "function": {
                "name": self.tool_id,
                "description": self.description,
                "parameters": parameter_schema,
            },
        }

    def invoke(self, arguments: Mapping[str, Any]) -> Any:
        parsed_arguments = self.arguments_model.model_validate(arguments)
        return self.function(**parsed_arguments.model_dump())
