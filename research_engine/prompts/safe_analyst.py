"""防御方读取高弹性提出的上修前提，寻找具体失效条件。"""

from ..risk.handoff import RiskHandoff
from .risk_review import render_risk_prompts


PROMPT_SNAPSHOT_ID = "safe_analyst_v2_neutral_v10"


def build_safe_prompts(request: RiskHandoff) -> tuple[str, str]:
    debate = request.risk_debate_state
    debate.require_next("Safe")
    turn = ("当前是首轮第二条发言。历史与最新激进观点是同一份高弹性发言。基准方尚未发言，不代其表态。"
            if debate.count == 1 else
            f"当前是第{debate.count // 3 + 1}轮。回应本轮高弹性观点和上轮基准观点，只从本轮高弹性发言引用。")
    system, user = render_risk_prompts(
        request.materials, debate, snapshot_id=PROMPT_SNAPSHOT_ID,
    )
    return system + (
        "\n【证据审阅规则】明确回应高弹性方至少一项具体上修前提，说明其可能失效的条件、"
        "对判断的影响和可核查的公开信号。区分已有反证和待验证风险。"
        "上游判断不是独立事实，单期现金流与利润的比较不能证明盈利质量。"
        "不得将材料缺失解读成风险已经发生或已经消失。遵守角色约束，不给出价格区间。"
        "‘激进观点’仅指 Risky Analyst 发言，不等于乐观研究员、分析师或经理的观点。"
        "高弹性方已经指出的局限应视为共识，不要凭空制造分歧。"
        "新闻标题或回退摘要只反映样本用词，不能据此判断市场共识、资金行为或投资者预期。"
    ), user + (
        f"\n研究截止日为 {request.materials.analysis_date}。{turn}"
        "主要风险、最脆弱的假设、优先验证的公开信号各保留 2 至 4 项。"
        "\n在‘最脆弱的假设’一节中必须使用一次固定格式 高弹性原文：「…」，"
        "从最新激进观点逐字摘录一项具体上修前提，选取连续短句，不改字、不省略。"
        "紧接着说明什么情况会让这条前提失效以及如何核验。其他风险以你自己的判断陈述。"
    ) + request.materials.checks.instruction
