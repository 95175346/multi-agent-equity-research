"""将工具证据序列化为模型消息可用的文本。"""

import json
from typing import Any


def serialize_tool_result(result: Any) -> str:
    """将工具结果变成可放入模型消息的文本。"""

    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False, default=str)
