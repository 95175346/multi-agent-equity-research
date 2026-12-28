"""Compatibility shim for the unified runtime settings."""

from research_engine.settings import (
    PROJECT_ROOT,
    Settings,
    get_settings,
    reset_settings_cache,
    validate_runtime_settings,
)

__all__ = [
    "PROJECT_ROOT",
    "Settings",
    "get_settings",
    "reset_settings_cache",
    "validate_runtime_settings",
]
