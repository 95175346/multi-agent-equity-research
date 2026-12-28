import unittest
from unittest.mock import patch

from httpx import Request, Response
from langchain_core.messages import AIMessage
from openai import APITimeoutError, AuthenticationError

from research_engine.reports.writer import ReportDraftError, write_report


class _FixedModel:
    def __init__(self, content):
        self._content = content

    def invoke(self, _messages):
        return AIMessage(content=self._content, response_metadata={"finish_reason": "stop"})


class _SequenceModel:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.messages = []

    def invoke(self, messages):
        self.messages.append(messages)
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


class ReportWriterTest(unittest.TestCase):
    def test_visible_tool_protocol_is_reported_without_discarding_nonempty_output(self):
        report, attempts = write_report(
            _FixedModel("正文\n<｜｜DSML｜｜ calls>"),
            [],
            "生成报告",
            check_layout=lambda _text: [],
            retry_instruction="",
        )

        self.assertIn("DSML", report)
        self.assertIn("成稿正文包含模型工具调用协议文本", attempts[0].issues[0])

    def test_explicit_retry_uses_validation_feedback_and_keeps_separate_usage(self):
        model = _SequenceModel([
            AIMessage(content="不完整", response_metadata={"finish_reason": "stop"},
                      usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}),
            AIMessage(content="修正后的报告", response_metadata={"finish_reason": "stop"},
                      usage_metadata={"input_tokens": 11, "output_tokens": 4, "total_tokens": 15}),
        ])

        report, attempts = write_report(
            model, [], "原始提示", check_layout=lambda text: ["缺少小节"] if text == "不完整" else [],
            retry_instruction="保留当前角色的范围。", recover=True,
        )

        self.assertEqual(report, "修正后的报告")
        self.assertEqual(len(model.messages), 2)
        self.assertIn("缺少小节", model.messages[1][-1].content)
        self.assertEqual([a.token_usage["total_tokens"] for a in attempts], [12, 15])
        self.assertEqual(attempts[0].issues, ["缺少小节"])

    @patch("research_engine.reports.writer.sleep")
    def test_timeout_reuses_original_prompt_and_authentication_does_not_retry(self, wait):
        request = Request("POST", "https://example.invalid")
        timeout = _SequenceModel([APITimeoutError(request=request), AIMessage(content="报告完成")])
        report, attempts = write_report(
            timeout, [], "原始提示", check_layout=lambda _: [], retry_instruction="", recover=True,
        )
        self.assertEqual(report, "报告完成")
        self.assertEqual(timeout.messages[0], timeout.messages[1])
        self.assertIn("APITimeoutError", attempts[0].issues[0])
        self.assertEqual(attempts[0].token_usage, {})
        wait.assert_called_once_with(1)

        rejected = _SequenceModel([
            AuthenticationError("invalid key", response=Response(401, request=request), body=None),
        ])
        with self.assertRaisesRegex(ReportDraftError, "AuthenticationError"):
            write_report(
                rejected, [], "原始提示", check_layout=lambda _: [], retry_instruction="", recover=True,
            )
        self.assertEqual(len(rejected.messages), 1)


if __name__ == "__main__":
    unittest.main()
