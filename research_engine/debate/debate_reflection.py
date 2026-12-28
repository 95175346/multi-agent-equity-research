"""从已完成的有序多空发言和有效裁决提炼一次整场教训。"""

from pathlib import Path

from ..prompts.registry import reflection_text
from time import perf_counter

from langchain_core.messages import HumanMessage, SystemMessage

from ..reports.writer import _check_response, _text_content
from ..tools.identifiers import RESEARCH_MANAGER_ID
from .lessons import parse_lesson


PROMPT = Path(__file__).parent.parent / "prompts" / "debate_reflection.txt"
DEBATE_TYPE = "investment_debate_state"


def build_debate_prompt(symbol: str, history: str, conclusion: str) -> str:
    """沿用原版分别截取历史和裁决的前 3000 字符，不截断工作流原文。"""
    if len(history) > 3000:
        history = history[:3000] + "\n...(多情景研究历史已截断)"
    if len(conclusion) > 3000:
        conclusion = conclusion[:3000] + "\n...(结论已截断)"
    return (f"## 股票：{symbol}\n\n### 多情景研究类型：多情景研究\n\n"
            f"### 多情景研究历史\n{history}\n\n### 最终裁决\n{conclusion}")


def _generate(model, prompt, trace):
    messages = [SystemMessage(content=reflection_text(PROMPT)),
                HumanMessage(content=prompt)]
    start = perf_counter()
    try:
        trace["called"] = True
        response = model.invoke(messages)
    finally:
        trace["model_ms"] = round((perf_counter() - start) * 1000)
    attempt = _check_response(response, [])
    trace.update(finish_reason=attempt.finish_reason, token_usage=attempt.token_usage)
    if (attempt.issues or response.response_metadata.get("status") == "incomplete"
            or response.additional_kwargs.get("tool_calls")):
        raise ValueError("反思模型响应异常")
    return parse_lesson(_text_content(response.content))


def save_debate_lesson(service, model, owner, request, conclusion, metadata):
    """模型失败则保存历史末段和裁决开头，独立记录生成与存储结果。"""
    trace = {"called": False, "write": "skipped", "generation": "skipped"}
    if not request.turn_history:
        return trace
    start = perf_counter()
    try:
        # 4.1 已核对顺序和完整性。只拼发言正文，不把每轮的输入快照重复注入。
        history = "\n".join(turn.output_text for turn in request.turn_history).strip()
        trace.update(turns=len(request.turn_history), history_chars=len(history),
                     history_truncated=len(history) > 3000, decision_truncated=len(conclusion) > 3000)
        try:
            if model is None:
                raise RuntimeError("未配置反思模型")
            prompt = build_debate_prompt(request.symbol, history, conclusion)
            content = _generate(model, prompt, trace)
            trace["generation"] = "reflected"
        except Exception as exc:
            trace.update(generation="fallback", generation_error=(
                "unavailable" if model is None else type(exc).__name__))
            content = (f"辩论反思 {request.symbol} ({DEBATE_TYPE})\n\n"
                       f"{history[-800:]}\n\n最终裁决: {conclusion[:300]}")
        # 同用户、同角色、同股、同任务，只有类型和反思来源与裁决不同。
        meta = dict(metadata, memory_kind="debate_lesson", source="reflection",
                    debate_type=DEBATE_TYPE, node_id="research_manager",
                    reflection_success=trace["generation"] == "reflected")
        saved = service.store(content, owner=owner, agent_id=RESEARCH_MANAGER_ID, metadata=meta)
        trace.update(write="saved" if saved else "failed", saved_id=saved)
    except Exception as exc:
        trace.update(write="failed", write_error=type(exc).__name__)
    finally:
        trace["duration_ms"] = round((perf_counter() - start) * 1000)
    return trace
