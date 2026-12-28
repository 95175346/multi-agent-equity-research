"""第三阶段的唯一入口。上游终止不代表已具备裁决条件。"""

from collections.abc import Callable
from time import perf_counter
from uuid import uuid4

from ..agents.research_manager import ManagerDecisionError
from ..debate.manager_handoff import ManagerHandoffError, build_research_manager_input
from ..schemas.research_manager import ManagerRun
from ..tools.identifiers import RESEARCH_MANAGER_ID
from .state import ResearchWorkflowState


def make_manager_node(agent: Callable) -> Callable:
    def decide(state: ResearchWorkflowState) -> dict:
        started = perf_counter()
        metrics = {"run_id": str(uuid4()), "task_id": state["task_id"],
                   "agent_id": RESEARCH_MANAGER_ID, "attempts": []}

        def finish(status: str, error: str | None = None, **updates) -> dict:
            metrics["node_duration_ms"] = round((perf_counter() - started) * 1000)
            metrics["status"] = status
            metrics["error"] = error
            return {"node_status": {"research_manager": status},
                    "manager_metrics": metrics, "investment_plan": "", **updates}

        try:
            request = build_research_manager_input(state)
        except ManagerHandoffError as exc:
            # 空材料跳过，讨论失败或历史不一致阻断。两种情况都不请求模型。
            return finish(exc.status, str(exc))

        try:
            run = ManagerRun.model_validate(agent(request))
            plan = run.decision.model_dump_json() if run.decision else ""
        except ManagerDecisionError as exc:
            run = exc.run
            candidate = run.fallback_candidate()
            if not candidate or not candidate.raw_text.strip():
                metrics.update(run.model_dump(mode="json", exclude={"decision"}))
                return finish("failed", str(exc))
            run.fallback_attempt = candidate.number
            if candidate.failure == "evidence_conflict":
                # 冲突裁决不能作为权威结论或写入记忆。风险阶段仍可复核本期材料。
                plan = request.checks.summary()
            else:
                plan = candidate.raw_text
        except Exception as exc:
            return finish("failed", f"经理执行异常（{type(exc).__name__}）")

        if not plan.strip() or not run.can_deliver(request.task_id, RESEARCH_MANAGER_ID):
            return finish("failed", "经理返回的任务、角色或裁决校验记录无效")
        # 结构化成功率单独保留。仅交付选中的正文或证据摘要，三个交接字段与摘要指向同一份内容。
        metrics.update(run.model_dump(mode="json", exclude={"decision"}))
        metrics["delivery_digest"] = request.delivery_digest(plan)
        debate = {**state["investment_debate_state"], "judge_decision": plan,
                  "current_response": plan}
        return finish("completed", investment_plan=plan, investment_debate_state=debate)

    return decide
