"""统一执行 LangGraph 并区分图错误和进度回调错误。"""

from collections.abc import Callable, Mapping
import logging
from typing import Any

from langgraph.graph.state import CompiledStateGraph

from .errors import WorkflowExecutionError


logger = logging.getLogger(__name__)


def execute_graph(
    graph: CompiledStateGraph,
    initial_state: Mapping[str, Any],
    *,
    task_id: str,
    on_progress: Callable[[dict[str, str]], None] | None = None,
) -> dict[str, Any]:
    """执行图，避免把图内部故障和外围进度保存故障混成同一类。"""

    try:
        if on_progress is None:
            return graph.invoke(initial_state)

        final_state = dict(initial_state)
        for current_state in graph.stream(initial_state, stream_mode="values"):
            final_state = current_state
            try:
                on_progress(dict(current_state["node_status"]))
            except Exception as exc:
                raise WorkflowExecutionError(
                    "progress_callback",
                    "progress_callback_error",
                    True,
                    f"任务进度回调失败（{type(exc).__name__}）",
                ) from exc
        return final_state
    except WorkflowExecutionError:
        logger.exception("Research progress callback failed task_id=%s", task_id)
        raise
    except Exception as exc:
        logger.exception(
            "Research graph execution failed task_id=%s error_type=%s",
            task_id,
            type(exc).__name__,
        )
        raise WorkflowExecutionError(
            "graph_execution",
            "graph_error",
            False,
            f"工作流执行失败（{type(exc).__name__}）",
        ) from exc
