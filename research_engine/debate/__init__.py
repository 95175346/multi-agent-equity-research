"""研究版投资研究讨论的状态与有限轮次协议。"""

from .state import (
    DebateParticipantResult,
    DebateState,
    DebateTurn,
    complete_parallel_opening,
    create_debate_state,
    record_sequential_turn,
    stop_debate,
)

__all__ = [
    "DebateParticipantResult",
    "DebateState",
    "DebateTurn",
    "complete_parallel_opening",
    "create_debate_state",
    "record_sequential_turn",
    "stop_debate",
]
