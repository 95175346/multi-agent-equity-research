"""Request schemas for the standalone research API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from research_engine.workflow.models import ResearchRequest


class ResearchTaskRequest(ResearchRequest):
    model: str = Field(min_length=1, max_length=150)
    with_researchers: bool = False
    with_manager: bool = False
    with_risk: bool = False
    with_final_brief: bool = False
    with_reflection: bool = False

    @model_validator(mode="after")
    def validate_stage_dependencies(self):
        if self.with_manager and not self.with_researchers:
            raise ValueError("研究经理需要先启用多空研究员")
        if self.with_risk and not self.with_manager:
            raise ValueError("风险研究需要先启用研究经理裁决")
        if self.with_final_brief and not self.with_risk:
            raise ValueError("研究整合员需要先启用风险评估师")
        if self.risk_self_debate is not None and not self.with_risk:
            raise ValueError("指定讨论模式需要启用风险研究")
        return self

    def pending_nodes(self) -> dict[str, str]:
        nodes = dict.fromkeys(self.enabled_analysts, "pending")
        if self.with_manager:
            nodes["research_manager"] = "pending"
        if self.with_risk:
            nodes["risk_handoff"] = "pending"
            nodes["risk_assessment"] = "pending"
        if self.with_final_brief:
            nodes["final_brief"] = "pending"
        return nodes


class ConfigTestRequest(BaseModel):
    """Explicit, non-persistent connection test request."""

    target: Literal["mongodb", "redis", "model", "embedding"]
    model_id: str | None = Field(default=None, max_length=150)
