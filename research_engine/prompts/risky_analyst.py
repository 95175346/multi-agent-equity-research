"""高弹性方首轮开场，后续轮次回应防御和基准观点。"""

from ..risk.handoff import RiskHandoff
from .risk_review import render_risk_prompts


PROMPT_SNAPSHOT_ID = "risky_analyst_v2_neutral_v10"


def build_risky_prompts(request: RiskHandoff) -> tuple[str, str]:
    data = request.materials
    debate = request.risk_debate_state
    debate.require_next("Risky")
    turn = ("这是风险讨论首条发言，防御方和基准方尚未发言。" if not debate.count else
            f"当前是第{debate.count // 3 + 1}轮。回应上轮防御方和基准方的最新观点，说明上修前提是否变化。")
    system, user = render_risk_prompts(
        data, request.risk_debate_state, snapshot_id=PROMPT_SNAPSHOT_ID,
    )
    review_rule = (
        "\n【证据审阅规则】上游观点可能推断过度。只审阅能改变当前结论的新增催化，"
        "不重复上游对股价支撑、市场反应或历史排名的推测。"
        "若引用单期现金流与净利润，在列出金额后明确写‘仅凭单期比较，无法判断盈利质量及其持续性’，"
        "不附加任何质量评级。估值分位缺失时仅列为待补数据。"
    )
    return system + review_rule, (
        user + f"\n研究截止日为 {data.analysis_date}。{turn}"
        "遵守本角色约束，不给出价格区间。经理裁决与研究员观点是待审阅的判断，不能充当独立证据。"
        "主要支撑证据逐条用‘已知事实、证据局限、待验证条件’展开。"
        + data.checks.instruction
    )
