"""基准方比较同一组证据下的上修条件与失效条件。"""

from ..risk.handoff import RiskHandoff
from .risk_review import render_risk_prompts


PROMPT_SNAPSHOT_ID = "neutral_analyst_v2_neutral_v10"


def build_neutral_prompts(request: RiskHandoff) -> tuple[str, str]:
    debate = request.risk_debate_state
    debate.require_next("Neutral")
    turn = ("这是首轮第三条发言，尚无此前基准观点。" if debate.count == 2 else
            f"当前是第{debate.count // 3 + 1}轮。仅引用本轮双方最新发言，说明与上轮相比基准情景是否变化。")
    system, user = render_risk_prompts(
        request.materials, request.risk_debate_state, snapshot_id=PROMPT_SNAPSHOT_ID,
    )
    return system + (
        "\n【证据审阅规则】只提出基准情景，最终风险裁决留给风险评估师。"
        "高弹性方和防御方的发言分别在独立观点、讨论历史和最新回应中重复出现，不能重复计权。"
        "同一事实被多人转述仍只有一个来源。两方观点不能替代工具事实。"
        "风险角色只指 Risky Analyst 和 Safe Analyst，勿将其他报告中的判断归给他们。"
        "双方提出的条件句必须保留条件语气，不得描述为他们已认定某事发生。"
        "不得虚构两种极端观点来论证基准情景。"
        "单期现金流与利润的比较不能确认盈利质量。数据缺失只限制判断，不能推断风险已发生或已消失。"
    ), user + (
        f"\n研究截止日为 {request.materials.analysis_date}。{turn}"
        "第一节的对照对象仅限高弹性方和防御方，使用这两个名称。"
        "不在此节复述第二阶段乐观、审慎研究员的分歧。先写两方共识。"
        "针对同一事项，分别说明高弹性方提出的上修前提、防御方提出的失效条件，"
        "解释当前哪项事实更可靠、哪些推断暂不采纳。双方若无事实冲突，说明关注点差异即可。"
        "第一节用固定格式各引用一次 高弹性原文：「…」 和 防御原文：「…」。"
        "两段须讨论同一个具体前提，各摘录对应角色自己的一段连续短句，不要引用防御方转引的对手原话。"
        "引文后比较双方的关注点和证据强弱，说明你的基准判断。其余部分只写你的分析，不替双方添加立场。"
        "将关键缺口对应到可核验的公开信号。全文简洁，后三节各列 2 至 4 项，不输出最终裁决、评分或操作建议。"
    ) + request.materials.checks.instruction
