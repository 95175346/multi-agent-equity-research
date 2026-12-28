"""投资研究讨论状态及确定性的有限轮次转换。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Stance = Literal["bull", "bear"]
TurnStatus = Literal["completed", "failed"]
DebateStatus = Literal["pending", "running", "completed", "partial", "failed", "stopped"]
DebatePhase = Literal["opening", "sequential", "finished"]
ResearchDepth = Literal["快速", "基础", "标准", "深度", "全面"]

_OPENING_ORDER: tuple[Stance, Stance] = ("bull", "bear")
_DEPTH_MAX_ROUNDS: dict[ResearchDepth, int] = {
    "快速": 1,
    "基础": 1,
    "标准": 1,
    "深度": 2,
    "全面": 3,
}


def max_rounds_for_depth(research_depth: ResearchDepth) -> int:
    """将用户可选的研究深度映射为讨论最大轮数。"""

    return _DEPTH_MAX_ROUNDS[research_depth]


class DebateParticipantResult(BaseModel):
    """单次研究员发言的结果，输入快照和发言原文随 State 保存。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    speaker: Stance
    status: TurnStatus
    input_snapshot: dict[str, str] = Field(default_factory=dict)
    output_text: str = ""
    decision_basis: list[str] = Field(default_factory=list)
    model_attempt: dict[str, Any] | None = None
    error_stage: str | None = None
    error_category: str | None = None
    error_summary: str | None = None
    retryable: bool = False

    @model_validator(mode="after")
    def validate_result(self) -> "DebateParticipantResult":
        if self.status == "completed" and not self.output_text:
            raise ValueError("成功的研究员发言必须包含 output_text")
        if self.status == "failed" and not (self.error_stage and self.error_category):
            raise ValueError("失败的研究员发言必须说明 error_stage 和 error_category")
        return self


class DebateTurn(BaseModel):
    """讨论历史中的一条发言记录。"""

    model_config = ConfigDict(extra="forbid")

    round_number: int = Field(ge=1)
    sequence_number: int = Field(ge=1)
    speaker: Stance
    status: TurnStatus
    # 共享正文只在讨论状态中保存一份，发言按字段名引用自己收到的材料。
    report_refs: tuple[str, ...] = ()
    input_snapshot: dict[str, str] = Field(default_factory=dict)
    output_text: str = ""
    decision_basis: list[str] = Field(default_factory=list)
    model_attempt: dict[str, Any] | None = None
    error_stage: str | None = None
    error_category: str | None = None
    error_summary: str | None = None
    retryable: bool = False


class DebateState(BaseModel):
    """可持久化的多空研究讨论状态。

    第 1 轮由双方并行开局。后续轮次按 bull、bear 顺序逐人回应。
    ``turn_history`` 保留每次模型调用的输入快照、输出和依据。
    """

    model_config = ConfigDict(extra="forbid")

    status: DebateStatus = "pending"
    phase: DebatePhase = "opening"
    max_rounds: int = Field(ge=1)
    round_number: int = Field(default=1, ge=1)
    completed_rounds: int = Field(default=0, ge=0)
    next_speakers: tuple[Stance, ...] = _OPENING_ORDER
    shared_reports: dict[str, str] = Field(default_factory=dict)
    turn_history: list[DebateTurn] = Field(default_factory=list)
    stop_reason: str | None = None

    @model_validator(mode="after")
    def validate_lifecycle(self) -> "DebateState":
        if self.completed_rounds > self.max_rounds:
            raise ValueError("completed_rounds 不能超过 max_rounds")
        if self.status == "completed" and self.completed_rounds != self.max_rounds:
            raise ValueError("completed 状态必须完成全部配置轮次")
        if self.status == "stopped" and not self.stop_reason:
            raise ValueError("stopped 状态必须记录 stop_reason")
        if self.phase == "finished" and self.next_speakers:
            raise ValueError("finished 阶段不能再有待发言者")
        expected_sequence = list(range(1, len(self.turn_history) + 1))
        actual_sequence = [turn.sequence_number for turn in self.turn_history]
        if actual_sequence != expected_sequence:
            raise ValueError("turn_history.sequence_number 必须连续且从 1 开始")
        for turn in self.turn_history:
            if not set(turn.report_refs).issubset(self.shared_reports):
                raise ValueError("发言引用了讨论快照中不存在的报告")
        return self


def create_debate_state(max_rounds: int, *, shared_reports: dict[str, str] | None = None) -> DebateState:
    """创建讨论初始状态，校验至少安排一轮。"""

    return DebateState(max_rounds=max_rounds, shared_reports=shared_reports or {})


def _to_turn(
    result: DebateParticipantResult, *, round_number: int, sequence: int,
    shared_reports: dict[str, str],
) -> DebateTurn:
    # 只从历史记录中抽出能精确还原的原文。原始个人发言保持不变。
    snapshot = result.input_snapshot.copy()
    refs = []
    for field, report in shared_reports.items():
        if field in snapshot:
            if snapshot.pop(field) != report:
                raise ValueError(f"发言输入与共享报告不一致：{field}")
            refs.append(field)
    return DebateTurn(
        round_number=round_number,
        sequence_number=sequence,
        speaker=result.speaker,
        status=result.status,
        report_refs=tuple(refs),
        input_snapshot=snapshot,
        output_text=result.output_text,
        decision_basis=result.decision_basis,
        model_attempt=result.model_attempt,
        error_stage=result.error_stage,
        error_category=result.error_category,
        error_summary=result.error_summary,
        retryable=result.retryable,
    )


def complete_parallel_opening(
    state: DebateState,
    results: tuple[DebateParticipantResult, DebateParticipantResult],
) -> DebateState:
    """按固定 bull/bear 顺序收录双方并行开局并确定下一步。"""

    if state.status != "pending" or state.phase != "opening" or state.turn_history:
        raise ValueError("并行开局只能应用于尚未开始的讨论")
    by_speaker = {result.speaker: result for result in results}
    if len(by_speaker) != 2 or set(by_speaker) != set(_OPENING_ORDER):
        raise ValueError("并行开局必须分别包含 bull 和 bear 的结果")

    turns = [
        _to_turn(
            by_speaker[speaker], round_number=1, sequence=index,
            shared_reports=state.shared_reports,
        )
        for index, speaker in enumerate(_OPENING_ORDER, start=1)
    ]
    failed_count = sum(turn.status == "failed" for turn in turns)
    if failed_count:
        return state.model_copy(update={
            "status": "failed" if failed_count == len(turns) else "partial",
            "phase": "finished",
            "next_speakers": (),
            "turn_history": turns,
        })

    if state.max_rounds == 1:
        return state.model_copy(update={
            "status": "completed",
            "phase": "finished",
            "completed_rounds": 1,
            "next_speakers": (),
            "turn_history": turns,
        })

    return state.model_copy(update={
        "status": "running",
        "phase": "sequential",
        "round_number": 2,
        "completed_rounds": 1,
        "next_speakers": ("bull",),
        "turn_history": turns,
    })


def record_sequential_turn(state: DebateState, result: DebateParticipantResult) -> DebateState:
    """收录一条轮流发言，并在轮次边界停止或推进。"""

    if state.status != "running" or state.phase != "sequential":
        raise ValueError("轮流发言只允许用于正在进行的 sequential 阶段")
    if not state.next_speakers or result.speaker != state.next_speakers[0]:
        expected = state.next_speakers[0] if state.next_speakers else "无"
        raise ValueError(f"发言顺序错误，当前应由 {expected} 发言")

    turn = _to_turn(
        result,
        round_number=state.round_number,
        sequence=len(state.turn_history) + 1,
        shared_reports=state.shared_reports,
    )
    history = [*state.turn_history, turn]
    if result.status == "failed":
        return state.model_copy(update={
            "status": "partial",
            "phase": "finished",
            "next_speakers": (),
            "turn_history": history,
        })

    if result.speaker == "bull":
        return state.model_copy(update={
            "turn_history": history,
            "next_speakers": ("bear",),
        })

    completed_rounds = state.completed_rounds + 1
    if completed_rounds == state.max_rounds:
        return state.model_copy(update={
            "status": "completed",
            "phase": "finished",
            "completed_rounds": completed_rounds,
            "next_speakers": (),
            "turn_history": history,
        })

    return state.model_copy(update={
        "round_number": state.round_number + 1,
        "completed_rounds": completed_rounds,
        "next_speakers": ("bull",),
        "turn_history": history,
    })


def stop_debate(state: DebateState, reason: str) -> DebateState:
    """因预先定义的结束条件提前结束讨论并保留已有发言。"""

    normalized_reason = reason.strip()
    if state.status not in {"pending", "running"}:
        raise ValueError("只有未结束的讨论可以提前停止")
    if not normalized_reason:
        raise ValueError("提前停止必须说明原因")
    return state.model_copy(update={
        "status": "stopped",
        "phase": "finished",
        "next_speakers": (),
        "stop_reason": normalized_reason,
    })
