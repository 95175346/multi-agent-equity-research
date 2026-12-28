import unittest
from unittest.mock import Mock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from research_engine.agents.tool_loop import (
    ToolCallOutcome,
    run_model_tool_loop,
)
from research_engine.observability import bind_task_id
from research_engine.schemas.common import ToolCallRecord


class ResearchToolLoopTest(unittest.TestCase):
    def test_shared_loop_applies_round_budget_and_continues_with_bound_messages(self):
        model = Mock()
        model.invoke.side_effect = [
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "evidence", "args": {"n": 1}, "id": "call_1", "type": "tool_call"},
                    {"name": "evidence", "args": {"n": 2}, "id": "call_2", "type": "tool_call"},
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "evidence", "args": {"n": 3}, "id": "call_3", "type": "tool_call"},
                ],
            ),
        ]
        execute_call = Mock(
            side_effect=lambda call: ToolCallOutcome(
                record=ToolCallRecord(
                    tool_name=call["name"],
                    arguments=call["args"],
                    success=True,
                ),
                content="evidence result",
            )
        )
        messages = [HumanMessage(content="collect evidence")]

        with self.assertLogs("research_engine.agents.tool_loop", level="INFO") as logs:
            with bind_task_id("context-task"):
                result = run_model_tool_loop(
                    agent_id="research_test_analyst",
                    task_id=None,
                    model_with_tools=model,
                    messages=messages,
                    allowed_tool_ids=("evidence",),
                    max_rounds=2,
                    max_calls_per_round=1,
                    too_many_calls_error="one call per round",
                    execute_call=execute_call,
                    should_stop=lambda records: any(record.success for record in records),
                    no_tool_call_error=lambda _: "tool call required",
                    exhausted_error=lambda _: "budget exhausted",
                )

        self.assertEqual(len(result.records), 3)
        self.assertEqual([record.success for record in result.records], [False, False, True])
        execute_call.assert_called_once()
        tool_messages = [message for message in result.messages if isinstance(message, ToolMessage)]
        self.assertEqual([message.tool_call_id for message in tool_messages], ["call_1", "call_2", "call_3"])
        self.assertEqual([message.status for message in tool_messages], ["error", "error", "success"])
        self.assertEqual(model.invoke.call_count, 2)
        self.assertTrue(any("task_id=context-task" in line for line in logs.output))

    def test_shared_loop_rejects_duplicate_call_ids_before_execution(self):
        model = Mock()
        model.invoke.return_value = AIMessage(
            content="",
            tool_calls=[
                {"name": "evidence", "args": {}, "id": "duplicate", "type": "tool_call"},
                {"name": "evidence", "args": {}, "id": "duplicate", "type": "tool_call"},
            ],
        )
        execute_call = Mock()

        with self.assertRaisesRegex(ValueError, "调用 ID 重复"):
            run_model_tool_loop(
                agent_id="research_test_analyst",
                task_id="task-2",
                model_with_tools=model,
                messages=[],
                allowed_tool_ids=("evidence",),
                max_rounds=1,
                execute_call=execute_call,
                should_stop=lambda _: False,
                no_tool_call_error=lambda _: "tool call required",
                exhausted_error=lambda _: "budget exhausted",
            )
        execute_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
