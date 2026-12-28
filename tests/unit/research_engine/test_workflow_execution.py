import unittest
from unittest.mock import Mock

from research_engine.workflow.errors import WorkflowExecutionError
from research_engine.workflow.execution import execute_graph


class WorkflowExecutionTest(unittest.TestCase):
    def test_progress_callback_failure_has_its_own_stage(self):
        graph = Mock()
        graph.stream.return_value = [{"node_status": {"market_analyst": "running"}}]

        with self.assertRaises(WorkflowExecutionError) as raised:
            execute_graph(
                graph,
                {"task_id": "task-progress"},
                task_id="task-progress",
                on_progress=lambda _: (_ for _ in ()).throw(OSError("database unavailable")),
            )

        self.assertEqual(raised.exception.stage, "progress_callback")
        self.assertEqual(raised.exception.category, "progress_callback_error")
        self.assertTrue(raised.exception.retryable)

    def test_graph_exception_is_wrapped_with_graph_stage(self):
        graph = Mock()
        graph.invoke.side_effect = RuntimeError("graph reducer failed")

        with self.assertRaises(WorkflowExecutionError) as raised:
            execute_graph(graph, {"task_id": "task-graph"}, task_id="task-graph")

        self.assertEqual(raised.exception.stage, "graph_execution")
        self.assertEqual(raised.exception.category, "graph_error")
        self.assertFalse(raised.exception.retryable)


if __name__ == "__main__":
    unittest.main()
