"""研究任务在同步 Agent 调用中的日志关联上下文。"""

from contextlib import contextmanager
from contextvars import ContextVar, Token
from collections.abc import Iterator


_task_id: ContextVar[str | None] = ContextVar("research_task_id", default=None)


def current_task_id() -> str | None:
    return _task_id.get()


@contextmanager
def bind_task_id(task_id: str) -> Iterator[None]:
    """在当前节点执行期间绑定 task_id，并在退出时恢复原上下文。"""

    token: Token[str | None] = _task_id.set(task_id)
    try:
        yield
    finally:
        _task_id.reset(token)
