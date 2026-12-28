"""风险评估师输出契约，字段与原版运行时 Schema 对齐。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class FinalRiskDecision(BaseModel):
    model_config = ConfigDict(extra="allow")

    action: Literal["乐观", "审慎", "中性"]
    confidence: float = Field(ge=0, le=1)
    price_analysis_range: str | None = None
    risk_reference_price: str | None = None
    risk_exposure_ratio: str | None = None
    reasoning: str = ""
    summary: str = ""
    risk_warning: str = ""


class RiskAssessmentOutput(BaseModel):
    model_config = ConfigDict(extra="allow")

    risk_level: Literal["低", "中", "高"]
    risk_score: float = Field(ge=0, le=1)
    reasoning: str
    key_risks: list[str] = Field(default_factory=list)
    risk_control: str = ""
    investment_adjustment: Literal["乐观", "审慎", "中性"]
    final_trade_decision: FinalRiskDecision


class RiskAssessmentRun(BaseModel):
    """节点交付正文、格式检查和兼容决策分别留存。"""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    prompt_snapshot_id: str
    report: str
    validation_status: Literal["passed", "failed"]
    validation_error: str | None = None
    final_trade_decision: dict
    attempts: list[dict] = Field(default_factory=list)
