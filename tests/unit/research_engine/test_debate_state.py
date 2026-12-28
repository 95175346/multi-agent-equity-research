import unittest

from pydantic import ValidationError

from research_engine.debate.state import (
    DebateParticipantResult,
    complete_parallel_opening,
    create_debate_state,
    max_rounds_for_depth,
    record_sequential_turn,
    stop_debate,
)


def participant(speaker, text=None, *, status="completed", **kwargs):
    values = {"speaker": speaker, "status": status, **kwargs}
    if status == "completed":
        values.setdefault("output_text", text or f"{speaker} 论证")
        values.setdefault("input_snapshot", {"market_report": "已输入的市场证据"})
        values.setdefault("decision_basis", ["引用已输入证据"])
    return DebateParticipantResult(**values)


class DebateStateTest(unittest.TestCase):
    def test_research_depth_maps_to_original_debate_round_limits(self):
        self.assertEqual(
            {depth: max_rounds_for_depth(depth) for depth in ("快速", "基础", "标准", "深度", "全面")},
            {"快速": 1, "基础": 1, "标准": 1, "深度": 2, "全面": 3},
        )

    def test_initial_state_sets_parallel_opening_and_positive_round_limit(self):
        state = create_debate_state(2)

        self.assertEqual(state.status, "pending")
        self.assertEqual(state.phase, "opening")
        self.assertEqual(state.next_speakers, ("bull", "bear"))
        with self.assertRaises(ValidationError):
            create_debate_state(0)

    def test_single_round_completes_after_parallel_opening_in_stable_order(self):
        state = complete_parallel_opening(
            create_debate_state(1),
            (participant("bear"), participant("bull")),
        )

        self.assertEqual(state.status, "completed")
        self.assertEqual(state.completed_rounds, 1)
        self.assertEqual(state.phase, "finished")
        self.assertEqual(state.next_speakers, ())
        self.assertEqual([turn.speaker for turn in state.turn_history], ["bull", "bear"])
        self.assertEqual(state.turn_history[0].input_snapshot["market_report"], "已输入的市场证据")
        self.assertEqual(state.turn_history[0].decision_basis, ["引用已输入证据"])

    def test_two_rounds_open_in_parallel_then_alternate_until_limit(self):
        state = complete_parallel_opening(
            create_debate_state(2),
            (participant("bull"), participant("bear")),
        )
        self.assertEqual((state.status, state.round_number, state.next_speakers),
                         ("running", 2, ("bull",)))

        state = record_sequential_turn(state, participant("bull", "回应审慎论点"))
        self.assertEqual(state.next_speakers, ("bear",))
        state = record_sequential_turn(state, participant("bear", "回应乐观论点"))

        self.assertEqual(state.status, "completed")
        self.assertEqual(state.completed_rounds, 2)
        self.assertEqual([turn.speaker for turn in state.turn_history],
                         ["bull", "bear", "bull", "bear"])
        self.assertEqual([turn.round_number for turn in state.turn_history], [1, 1, 2, 2])

    def test_early_stop_keeps_turn_history_and_explains_why(self):
        state = complete_parallel_opening(
            create_debate_state(3),
            (participant("bull"), participant("bear")),
        )
        state = record_sequential_turn(state, participant("bull"))
        state = stop_debate(state, "关键判断已无新增证据")

        self.assertEqual(state.status, "stopped")
        self.assertEqual(state.stop_reason, "关键判断已无新增证据")
        self.assertEqual(state.next_speakers, ())
        self.assertEqual(len(state.turn_history), 3)

    def test_opening_participant_failure_is_preserved_and_stops_debate(self):
        failed = participant(
            "bear",
            status="failed",
            error_stage="agent_execution",
            error_category="model_error",
            retryable=True,
        )
        state = complete_parallel_opening(
            create_debate_state(2), (participant("bull"), failed)
        )

        self.assertEqual(state.status, "partial")
        self.assertEqual(state.phase, "finished")
        self.assertEqual(state.next_speakers, ())
        self.assertEqual(state.turn_history[1].error_stage, "agent_execution")
        self.assertTrue(state.turn_history[1].retryable)

    def test_both_opening_participants_failing_marks_debate_failed(self):
        failures = tuple(
            participant(
                speaker,
                status="failed",
                error_stage="agent_assembly",
                error_category="configuration_error",
            )
            for speaker in ("bull", "bear")
        )

        state = complete_parallel_opening(create_debate_state(1), failures)

        self.assertEqual(state.status, "failed")
        self.assertEqual(state.phase, "finished")
        self.assertEqual(len(state.turn_history), 2)

    def test_sequential_failure_is_recorded_and_blocks_more_turns(self):
        state = complete_parallel_opening(
            create_debate_state(2),
            (participant("bull"), participant("bear")),
        )
        state = record_sequential_turn(state, participant("bull"))
        failed = participant(
            "bear",
            status="failed",
            error_stage="report_validation",
            error_category="invalid_output",
        )
        state = record_sequential_turn(state, failed)

        self.assertEqual(state.status, "partial")
        self.assertEqual(state.turn_history[-1].error_category, "invalid_output")
        with self.assertRaises(ValueError):
            record_sequential_turn(state, participant("bull"))

    def test_wrong_speaker_and_missing_failure_diagnostics_are_rejected(self):
        state = complete_parallel_opening(
            create_debate_state(2),
            (participant("bull"), participant("bear")),
        )
        with self.assertRaisesRegex(ValueError, "当前应由 bull 发言"):
            record_sequential_turn(state, participant("bear"))
        with self.assertRaises(ValidationError):
            participant("bear", status="failed")


if __name__ == "__main__":
    unittest.main()
