"""经理按同股历史经验辅助裁决。检索、保存各自降级，不重跑裁决。"""

from time import perf_counter

from ..agents.research_manager import ManagerDecisionError
from ..tools.identifiers import RESEARCH_MANAGER_ID
from .debate_reflection import save_debate_lesson
from .manager_handoff import ResearchManagerInput


def build_manager_query(request: ResearchManagerInput, *, preview: bool = False) -> str:
    # 原版通用上限为四项。当前只有双方最终发言，没有筹码报告。
    parts = [f"股票代码: {request.symbol}", "管理者类型: research", "历史管理决策"]
    for field in ("bull_report", "bear_report"):
        text = getattr(request, field)
        if text:
            excerpt = text[:200]
            parts.append(f"{field}: <{len(excerpt)}字>" if preview else f"{field}: {excerpt}")
    return "\n".join(parts)


class ManagerMemory:
    def __init__(self, service, owner: str, reflection_model=None):
        if not owner or not owner.strip():
            raise ValueError("经理记忆需要明确的用户范围")
        self.service = service
        self.reflection_model = reflection_model
        self.owner = f"research:{owner}"

    def _recall(self, request, trace):
        # 只留查询结构和截取长度，原文在本次检索和模型上下文中使用。
        trace["query_preview"] = build_manager_query(request, preview=True)
        trace["filters"] = dict(user="当前用户", agent_id=RESEARCH_MANAGER_ID,
                                ticker=request.symbol, scope="agent_experience",
                                exclude_task=request.task_id, through=request.analysis_date)
        if self.service is None:
            trace["recall"] = "unavailable"
            return ""
        start = perf_counter()
        try:
            hits = self.service.recall(build_manager_query(request), owner=self.owner,
                                       agent_id=RESEARCH_MANAGER_ID, request=request,
                                       scope="agent_experience")
            lines, seen, candidates = [], set(), []
            for rank, hit in enumerate(hits[:3], 1):
                use = hit.id not in seen and bool(hit.memory.strip())
                candidates.append(dict(rank=rank, id=hit.id, score=hit.score,
                                       kind=hit.metadata.get("memory_kind"), injected=use))
                if use:
                    seen.add(hit.id)
                    lines.append(f"[相似度: {hit.score:.2f}] {hit.memory}")
            trace.update(recall="hit" if lines else "empty", candidates=candidates,
                         injected_count=len(lines))
            return "【历史管理经验】\n" + "\n\n".join(lines) if lines else ""
        except Exception as exc:
            trace.update(recall="failed", recall_error=type(exc).__name__)
            return ""
        finally:
            trace["recall_ms"] = round((perf_counter() - start) * 1000)

    def run(self, agent, request: ResearchManagerInput):
        trace = {"write": "skipped", "candidates": [], "injected_count": 0}
        context = self._recall(request, trace)
        try:
            run = agent(request, memory_context=context)
        except ManagerDecisionError as exc:
            exc.run.memory = trace
            raise
        run.memory = trace
        # 用语告警不阻止本轮风险研究，但不把待核实的裁决写入长期记忆。
        if (self.service is None or not run.can_deliver(request.task_id, RESEARCH_MANAGER_ID)
                or run.validation_warning):
            return run
        metadata = dict(ticker=request.symbol, symbol=request.symbol, object_type="stock",
                        object_key=request.symbol, task_id=request.task_id,
                        analysis_date=request.analysis_date, scope="agent_experience",
                        manager_type="research", output_field="investment_plan",
                        memory_kind="manager_decision", source="manager_agent_runtime")
        conclusion = run.decision.model_dump_json()
        start = perf_counter()
        try:
            saved = self.service.store(conclusion, owner=self.owner,
                                       agent_id=RESEARCH_MANAGER_ID, metadata=metadata)
            trace.update(write="saved" if saved else "failed", saved_id=saved)
        except Exception as exc:
            trace.update(write="failed", write_error=type(exc).__name__)
        finally:
            trace["write_ms"] = round((perf_counter() - start) * 1000)
        # 经理已完成有效裁决。原文保存失败也不阻止整场反思，只在裁决后执行一次。
        trace["debate_reflection"] = save_debate_lesson(
            self.service, self.reflection_model, self.owner, request, conclusion, metadata,
        )
        return run
