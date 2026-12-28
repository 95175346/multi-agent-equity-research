"""研究节点共用的异常分类和安全错误摘要。"""

from dataclasses import dataclass

from openai import APIError
from pymongo.errors import PyMongoError

from .updates import StateUpdateError


@dataclass(frozen=True)
class ClassifiedNodeError:
    stage: str
    category: str
    retryable: bool
    summary: str


class WorkflowExecutionError(RuntimeError):
    """LangGraph 执行或进度回调失败时保留可持久化的阶段信息。"""

    def __init__(self, stage: str, category: str, retryable: bool, summary: str) -> None:
        super().__init__(summary)
        self.stage = stage
        self.category = category
        self.retryable = retryable

    def to_dict(self) -> dict[str, str | bool]:
        return {
            "summary": str(self),
            "error_stage": self.stage,
            "error_category": self.category,
            "retryable": self.retryable,
        }


def classify_node_error(error: Exception) -> ClassifiedNodeError:
    """把底层异常归为可供任务记录和页面定位的阶段类别。"""

    if isinstance(error, StateUpdateError):
        return ClassifiedNodeError("state_update", "state_update_error", False, str(error))
    if isinstance(error, APIError):
        return ClassifiedNodeError("model_request", "provider_error", True,
                                   f"模型请求失败（{type(error).__name__}）")
    if isinstance(error, PyMongoError):
        return ClassifiedNodeError("evidence_query", "database_error", True,
                                   "无法读取共享 MongoDB")
    if hasattr(error, "attempts"):
        return ClassifiedNodeError("report_draft", "draft_error", False, str(error))
    if isinstance(error, (ValueError, TypeError)):
        return ClassifiedNodeError("agent_contract", "validation_error", False, str(error))
    if isinstance(error, RuntimeError):
        return ClassifiedNodeError("agent_execution", "execution_error", False, str(error))
    return ClassifiedNodeError(
        "agent_execution", "unexpected_error", False,
        f"分析师执行失败（{type(error).__name__}），请查看日志",
    )
