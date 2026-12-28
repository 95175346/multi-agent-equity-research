"""AKShare runtime controls shared by bootstrap scripts and research tools."""

from __future__ import annotations

import inspect
import queue
import threading
import time
from typing import Any, Callable, TypeVar

from ..settings import get_settings

T = TypeVar("T")


class AkShareDisabledError(RuntimeError):
    """Raised when the configured data source is disabled."""


def _accepts_explicit_timeout(func: Callable[..., Any]) -> bool:
    try:
        return "timeout" in inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False


def _call_with_timeout(func: Callable[..., T], timeout: float, args: tuple[Any, ...], kwargs: dict[str, Any]) -> T:
    """Enforce a caller-side timeout for SDK calls without a timeout parameter."""

    result_queue: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def runner() -> None:
        try:
            result_queue.put_nowait((True, func(*args, **kwargs)))
        except BaseException as exc:  # pragma: no cover - defensive bridge from worker thread
            result_queue.put_nowait((False, exc))

    worker = threading.Thread(target=runner, name="akshare-call", daemon=True)
    worker.start()
    try:
        ok, value = result_queue.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError(f"AKShare 调用超过 {timeout:g} 秒") from None
    if ok:
        return value
    raise value


def call_akshare(func: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    settings = get_settings()
    if not bool(getattr(settings, "AKSHARE_ENABLED", True)):
        raise AkShareDisabledError("AKShare 数据源已禁用")
    timeout = float(getattr(settings, "AKSHARE_TIMEOUT_SECONDS", 15.0) or 15.0)
    supports_timeout = _accepts_explicit_timeout(func)
    if supports_timeout and "timeout" not in kwargs:
        kwargs["timeout"] = timeout
    attempts = 1 + max(0, int(getattr(settings, "AKSHARE_MAX_RETRIES", 0) or 0))
    for attempt in range(attempts):
        try:
            if supports_timeout:
                return func(*args, **kwargs)
            return _call_with_timeout(func, timeout, args, kwargs)
        except Exception:
            if attempt + 1 >= attempts:
                raise
            time.sleep(min(0.5, 0.1 * (attempt + 1)))
    raise RuntimeError("AKShare 调用未返回结果")
