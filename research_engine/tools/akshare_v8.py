"""串行执行会初始化 py_mini_racer V8 上下文的 AKShare 调用。"""

from threading import RLock
from typing import Callable, TypeVar

T = TypeVar("T")
AKSHARE_V8_LOCK = RLock()


def serialized_v8_call(func: Callable[..., T], /, *args, **kwargs) -> T:
    """AKShare 的部分接口通过 py_mini_racer 创建 V8，并发初始化会崩溃进程。"""

    with AKSHARE_V8_LOCK:
        return func(*args, **kwargs)
