"""风险评估师。空答或长度不足时共用一次重试，保留非空原文。"""

import json
import re
from time import perf_counter, sleep
from typing import Any

from langchain_core.messages import AIMessage
from pydantic import ValidationError

from ..assembly.model_client import expand_thinking_budget
from ..prompts.risk_manager import PROMPT_SNAPSHOT_ID, build_risk_manager_messages
from ..risk.assessment_handoff import RiskAssessmentInput
from ..schemas.risk_manager import RiskAssessmentOutput, RiskAssessmentRun
from ..reports.writer import LENGTH_LIMITS, _check_response, _text_content


def _default_decision() -> dict:
    return {
        "action": "中性",
        "confidence": 0.5,
        "price_analysis_range": None,
        "risk_reference_price": None,
        "risk_exposure_ratio": "5%",
        "reasoning": "风险评估数据不足，建议谨慎观望",
        "summary": "数据不足，建议观望",
        "risk_warning": "请等待更多分析数据",
    }


def _extract_compat_decision(text: str) -> dict:
    try:
        fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S)
        data = json.loads(fenced.group(1) if fenced else text)
    except (ValueError, TypeError):
        return _default_decision()

    if not isinstance(data, dict):
        return _default_decision()

    action_mapping = {
        "买入": "乐观", "加仓": "乐观", "看涨": "乐观", "乐观": "乐观",
        "卖出": "审慎", "减仓": "审慎", "清仓": "审慎", "看跌": "审慎", "审慎": "审慎",
        "持有": "中性", "中性": "中性",
    }
    candidate = data.get("final_trade_decision")
    if isinstance(candidate, dict):
        decision = dict(candidate)
        action = decision.get("action") or decision.get("analysis_view") or "中性"
        decision["action"] = action_mapping.get(action, action) if isinstance(action, str) else "中性"
        confidence = decision.get("confidence", 0.5)
        if isinstance(confidence, (int, float)) and confidence > 1:
            decision["confidence"] = confidence / 100
        risk_score = data.get("risk_score")
        if isinstance(risk_score, (int, float)):
            decision["risk_score"] = risk_score / 100 if risk_score > 1 else risk_score
        return decision

    risk_score = data.get("risk_score", 0.5)
    if not isinstance(risk_score, (int, float)) or isinstance(risk_score, bool):
        risk_score = 0.5
    risk_score = risk_score / 100 if risk_score > 1 else risk_score
    adjustment = data.get("investment_adjustment", "中性")
    if not isinstance(adjustment, str):
        adjustment = "中性"
    key_risks = data.get("key_risks")
    return {
        "action": action_mapping.get(adjustment, adjustment),
        "confidence": 1 - risk_score,
        "price_analysis_range": None,
        "risk_reference_price": None,
        "risk_exposure_ratio": "5%",
        "reasoning": data.get("reasoning", ""),
        "summary": f"风险等级: {data.get('risk_level', '中')}",
        "risk_warning": ", ".join(key_risks[:3]) if isinstance(key_risks, list) else "",
    }


class RiskManagerAgent:
    agent_id = "research_risk_manager"

    def __init__(self, model: Any):
        if not callable(getattr(model, "invoke", None)):
            raise ValueError("风险评估师需要可调用的聊天模型")
        self._model = model

    def __call__(self, request: RiskAssessmentInput) -> RiskAssessmentRun:
        request = RiskAssessmentInput.model_validate(request)
        messages = build_risk_manager_messages(request)
        attempts = []
        raw_text = ""
        payload = ""
        model = self._model
        validation_error = "empty_response"
        for number in (1, 2):
            started = perf_counter()
            attempt = {"number": number, "status": "pending", "duration_ms": 0}
            limit = getattr(model, "max_tokens", None)
            if isinstance(limit, int):
                attempt["max_tokens"] = limit
            attempts.append(attempt)
            try:
                response = model.invoke(messages)
            except Exception as exc:
                if not raw_text:
                    raise
                attempt.update(status="failed", error=type(exc).__name__,
                               duration_ms=round((perf_counter() - started) * 1000))
                break
            attempt["duration_ms"] = round((perf_counter() - started) * 1000)
            if not isinstance(response, AIMessage):
                attempt.update(status="failed", error="invalid_response")
                break
            text = _text_content(response.content)
            record = _check_response(response, [])
            attempt.update(status="completed", finish_reason=record.finish_reason,
                           token_usage=record.token_usage, nonempty=bool(text.strip()), response_received=True)
            if number == 1 and record.finish_reason in LENGTH_LIMITS:
                model = expand_thinking_budget(model)
            if not text.strip():
                attempt["status"] = "empty"
                if number == 1:
                    sleep(5)
                continue

            # 首次截断后，第二次请求若为空或异常，仍按原版保留上一次非空正文。
            raw_text = text
            fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", raw_text, re.I | re.S)
            payload = fenced.group(1) if fenced else raw_text
            try:
                parsed = RiskAssessmentOutput.model_validate(json.loads(payload))
            except (ValueError, TypeError) as exc:
                validation_error = type(exc).__name__
                if isinstance(exc, ValidationError):
                    fields = [".".join(map(str, issue["loc"])) or "根对象"
                              for issue in exc.errors(include_input=False)]
                    validation_error = "以下字段格式不符合要求：" + "、".join(fields)
                if record.finish_reason not in LENGTH_LIMITS:
                    break
                attempt["status"] = "truncated"
                continue
            return RiskAssessmentRun(
                task_id=request.task_id, prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
                report=raw_text, validation_status="passed",
                final_trade_decision=parsed.final_trade_decision.model_dump(), attempts=attempts,
            )

        if not raw_text.strip():
            return RiskAssessmentRun(task_id=request.task_id, prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
                                     report="", validation_status="failed", validation_error="empty_response",
                                     final_trade_decision=_default_decision(), attempts=attempts)
        return RiskAssessmentRun(task_id=request.task_id, prompt_snapshot_id=PROMPT_SNAPSHOT_ID,
                                 report=raw_text, validation_status="failed", validation_error=validation_error,
                                 final_trade_decision=_extract_compat_decision(payload), attempts=attempts)
