"""区分结构化裁决和仅供风险复核的原文。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

from .common import MarketReportAttempt


class ResearchManagerOutput(BaseModel):
    """对应原版十字段。附加字段不进入下游，空白摘要和推理不可交付。"""

    model_config = ConfigDict(str_strip_whitespace=True, hide_input_in_errors=True)

    analysis_view: Literal["乐观", "审慎", "中性"]
    confidence: float = Field(ge=0, le=1, strict=True)
    risk_score: float = Field(ge=0, le=1, strict=True)
    summary: str = Field(min_length=1)
    reasoning: str = Field(min_length=1)
    core_evidence: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    invalidation_conditions: list[str] = Field(default_factory=list)
    watch_items: list[str] = Field(default_factory=list)
    risk_warning: str = ""


class ManagerAttempt(MarketReportAttempt):
    """一次 invoke 一条记录。None 表示该检查未执行，未知用量不补零。"""

    number: int
    model: str | None = None
    duration_ms: int = 0
    response_received: bool = False
    nonempty: bool | None = None
    json_valid: bool | None = None
    schema_valid: bool | None = None
    content_valid: bool | None = None
    failure: str | None = None
    # 仅由节点选取可交付的正文，指标不保存候选原文。
    raw_text: str = Field(default="", exclude=True, repr=False)


class ManagerRun(BaseModel):
    task_id: str
    agent_id: str
    prompt_snapshot_id: str
    prompt_revision: str = "neutral-v12-evidence-12"
    attempts: list[ManagerAttempt] = Field(default_factory=list)
    duration_ms: int = 0
    decision: ResearchManagerOutput | None = None
    fallback_attempt: int | None = Field(default=None, ge=1, strict=True)
    # 不含用户标识、查询正文和历史裁决原文，随节点指标一起保存。
    memory: dict = Field(default_factory=lambda: {"recall": "disabled", "write": "disabled"})

    @computed_field
    @property
    def validation_warning(self) -> str | None:
        if self.fallback_attempt is not None:
            if self.attempts and self.attempts[-1].failure == "evidence_conflict":
                return "研究裁决与本期证据冲突，已隔离该裁决，仅交付工具摘要供风险复核。"
            return "研究裁决未通过结构校验，原文可能不完整，仅供核对。风险研究将依据本期材料复核。"
        if not self.attempts or self.decision is None:
            return None
        last = self.attempts[-1]
        if (last.failure is None and last.content_valid is False and last.issues
                and all(issue.startswith("prohibited_content:") for issue in last.issues)):
            return "研究裁决含交易或价格相关用语，可能涉及第三方引述，请结合原始材料核对。"
        return None

    def fallback_candidate(self) -> ManagerAttempt | None:
        """只接收已尝试解析的非空正文。补调为空或请求失败时可取回首次截断的正文。"""
        for attempt in reversed(self.attempts):
            if attempt.failure in {"empty", "request_error"} or (
                    attempt.failure == "truncated" and attempt.nonempty is False):
                continue
            if (attempt.failure == "evidence_conflict" and attempt.response_received
                    and attempt.nonempty and attempt.content_valid is False and attempt.issues):
                return attempt
            if (attempt.failure in {"invalid_json", "invalid_schema", "truncated"}
                    and attempt.response_received and attempt.nonempty
                    and (attempt.json_valid is False or attempt.schema_valid is False)
                    and attempt.content_valid is not False):
                return attempt
            break
        return None

    def can_deliver(self, task_id: str, agent_id: str) -> bool:
        if self.task_id != task_id or self.agent_id != agent_id or not self.attempts:
            return False
        if self.fallback_attempt is not None:
            candidate = self.fallback_candidate()
            return self.decision is None and candidate is not None and candidate.number == self.fallback_attempt
        if self.decision is None:
            return False
        last = self.attempts[-1]
        return all((last.response_received, last.nonempty, last.json_valid, last.schema_valid,
                    last.content_valid or self.validation_warning is not None, last.failure is None))

    @computed_field
    @property
    def retry_count(self) -> int:
        return max(0, len(self.attempts) - 1)

    @computed_field
    @property
    def first_success(self) -> bool:
        return self.decision is not None and len(self.attempts) == 1

    @computed_field
    @property
    def final_success(self) -> bool:
        return self.decision is not None
