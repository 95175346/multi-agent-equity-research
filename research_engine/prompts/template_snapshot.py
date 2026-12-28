"""Render a Community template with the current task inputs."""
import re
from typing import Mapping

from .registry import bound_template
from .community import GUARD as COMPLIANCE_GUARD, community_bundle

_DOUBLE_BRACE = re.compile(r"\{\{([^}]+)\}\}")
_SINGLE_BRACE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def matches_contract(snapshot: dict, expected: dict) -> bool:
    if snapshot.get("profile") == "community":
        fields = ("system_prompt",) if expected["snapshot_id"].endswith("_reflection") else ("system_prompt", "user_prompt")
        return (snapshot.get("slot") == expected["snapshot_id"]
                and snapshot.get("edition") == 1
                and all(isinstance(snapshot.get("content", {}).get(k), str)
                        and snapshot["content"][k].strip() for k in fields))
    return False


def _load_snapshot(filename: str) -> dict[str, object]:
    template = bound_template(filename)
    if template is not None:
        return template
    # Offline demo calls without a task context use the built-in Community release.
    return community_bundle()[filename]


def render_template_text(template: str, variables: Mapping[str, object]) -> str:
    """Render the same simple single and double brace placeholders as V2."""

    rendered = _DOUBLE_BRACE.sub(
        lambda match: str(variables.get(match.group(1).strip()) or ""),
        template,
    )
    return _SINGLE_BRACE.sub(
        lambda match: str(variables.get(match.group(1)) or ""),
        rendered,
    )


def build_snapshot_prompts(
    filename: str,
    variables: Mapping[str, object],
    *,
    tool_guidance_override: str | None = None,
) -> tuple[str, str]:
    content = _load_snapshot(filename)["content"]
    assert isinstance(content, dict)
    rendered = {
        key: render_template_text(str(value or ""), variables)
        for key, value in content.items()
        if isinstance(value, str)
    }
    if tool_guidance_override is not None:
        rendered["tool_guidance"] = tool_guidance_override

    parts = []
    for key in (
        "system_prompt",
        "tool_guidance",
        "analysis_requirements",
        "output_format",
        "constraints",
    ):
        value = rendered.get(key, "")
        if value:
            parts.append(value if not parts else "\n\n" + value)

    return "\n".join(parts), rendered.get("user_prompt", "")
