"""当前研究 Agent 的注册定义和环境装配函数。"""

from collections.abc import Mapping
from functools import partial
import re
from typing import Any

from ..agents.extension_analysts import ExtensionAnalyst, ExtensionOutput, SNAPSHOTS
from ..tools.extension_analysts import CHIP_TOOL, VALUATION_TOOLS
from ..agents.fundamentals import FundamentalsAnalystAgent
from ..agents.bull_researcher import BullResearcherAgent
from ..agents.bear_researcher import BearResearcherAgent
from ..agents.index_environment import IndexEnvironmentAnalystAgent
from ..agents.market import MarketAnalystAgent
from ..agents.news import NewsAnalystAgent
from ..agents.sector import SectorAnalystAgent
from ..agents.social import SocialMediaAnalystAgent
from ..agents.registry import AgentDefinition, ResearchAgentRegistry
from ..agents.research_manager import ResearchManagerAgent
from ..agents.risk_manager import RiskManagerAgent
from ..agents.final_brief import FinalBriefAgent
from ..agents.risky_analyst import RiskyAnalystAgent, RiskyAnalystOutput
from ..agents.safe_analyst import SafeAnalystAgent, SafeAnalystOutput
from ..agents.neutral_analyst import NeutralAnalystAgent, NeutralAnalystOutput
from ..agents.risk_self_debate import RiskSelfDebateAgent, RiskSelfDebateOutput
from ..prompts.neutral_analyst import PROMPT_SNAPSHOT_ID as NEUTRAL_PROMPT_ID
from ..prompts.safe_analyst import PROMPT_SNAPSHOT_ID as SAFE_PROMPT_ID
from ..prompts.risky_analyst import PROMPT_SNAPSHOT_ID as RISKY_PROMPT_ID
from ..prompts.risk_self_debate import PROMPT_SNAPSHOT_ID as SELF_DEBATE_PROMPT_ID
from ..prompts.final_brief import PROMPT_SNAPSHOT_ID as FINAL_BRIEF_PROMPT_ID
from ..risk.handoff import RiskHandoff
from ..debate.manager_handoff import ResearchManagerInput
from ..prompts.research_manager import PROMPT_SNAPSHOT_ID as MANAGER_PROMPT_ID
from ..schemas.research_manager import ManagerRun
from ..risk.assessment_handoff import RiskAssessmentInput
from ..schemas.risk_manager import RiskAssessmentRun
from ..schemas.final_brief import FinalBriefInput, FinalBriefOutput
from ..examples.fundamentals_report import render_sample_report
from ..examples.fundamentals_sample import DEMO_REQUEST
from ..examples.scripted_model import ScriptedReportModel, ScriptedToolCallingModel
from ..schemas.fundamentals import FundamentalsRequest, FundamentalsAnalystOutput
from ..schemas.index_environment import (
    IndexEnvironmentAnalystOutput,
    IndexEnvironmentRequest,
)
from ..schemas.market import MarketAnalystOutput
from ..schemas.news import NewsAnalystOutput, NewsRequest
from ..schemas.sector import SectorAnalystOutput, SectorRequest
from ..schemas.social import SocialAnalystOutput, SocialRequest
from ..schemas.researcher import (
    BearResearcherInput,
    BearResearcherOutput,
    BullResearcherInput,
    BullResearcherOutput,
)
from ..tools.bindings import ResearchToolBindings
from ..persistence.mongo_bindings import MongoToolBindings
from ..tools.fundamentals import load_demo_fundamentals_tool, load_mongo_fundamentals_tool
from ..tools.identifiers import (
    FUNDAMENTALS_ANALYST_ID,
    BULL_RESEARCHER_ID,
    BEAR_RESEARCHER_ID,
    RESEARCH_MANAGER_ID,
    RISK_MANAGER_ID,
    FINAL_BRIEF_ID,
    RISKY_ANALYST_ID,
    SAFE_ANALYST_ID,
    NEUTRAL_ANALYST_ID,
    RISK_SELF_DEBATE_ID,
    INDEX_ENVIRONMENT_ANALYST_ID,
    MARKET_ANALYST_ID,
    NEWS_ANALYST_ID,
    NEWS_TOOL_IDS,
    SECTOR_ANALYST_ID,
    SOCIAL_ANALYST_ID,
    SOCIAL_TOOL_ID,
)
from ..tools.market import load_demo_market_tool, load_mongo_market_tool
from ..tools.news import load_demo_news_tools, load_news_tools
from ..tools.sector import demo_sector_report, fetch_sector_report
from ..tools.social import load_demo_social_tool, load_social_tool
from ..tools.index_environment import demo_index_environment_report, fetch_index_environment_report
from ..tools.registry import ResearchToolRegistry
from ..workflow.node_adapters import DEFAULT_NODE_ADAPTERS
from ..workflow.models import MarketAnalystInput


_NODE_ADAPTER_KEYS = {
    MARKET_ANALYST_ID: "market_analyst",
    FUNDAMENTALS_ANALYST_ID: "fundamentals_analyst",
    INDEX_ENVIRONMENT_ANALYST_ID: "index_analyst",
    SECTOR_ANALYST_ID: "sector_analyst",
    NEWS_ANALYST_ID: "news_analyst",
    SOCIAL_ANALYST_ID: "social_analyst",
    "research_chip_analyst": "chip_analyst",
    "research_valuation_analyst": "valuation_analyst",
}


def _market_agent(model: Any, dependencies: Mapping[str, Any]) -> MarketAnalystAgent:
    tool = (
        load_mongo_market_tool(
            dependencies["database"],
            lookback_days=dependencies["lookback_days"],
        )
        if "database" in dependencies
        else load_demo_market_tool()
    )
    registry = ResearchToolRegistry([tool])
    bindings = (
        MongoToolBindings(dependencies["database"])
        if "database" in dependencies
        else ResearchToolBindings({MARKET_ANALYST_ID: [tool.tool_id]})
    )
    return MarketAnalystAgent(
        agent_id=MARKET_ANALYST_ID,
        model=model,
        tool_registry=registry,
        tool_bindings=bindings,
        max_tool_rounds=dependencies["agent_definition"].tool_policy["max_tool_rounds"],
        max_tool_calls_per_round=dependencies["agent_definition"].tool_policy[
            "max_tool_calls_per_round"
        ],
    )


def _fundamentals_agent(model: Any, dependencies: Mapping[str, Any]) -> FundamentalsAnalystAgent:
    tool = (
        load_mongo_fundamentals_tool(dependencies["database"])
        if "database" in dependencies
        else load_demo_fundamentals_tool()
    )
    registry = ResearchToolRegistry([tool])
    bindings = ResearchToolBindings({FUNDAMENTALS_ANALYST_ID: [tool.tool_id]})
    return FundamentalsAnalystAgent(
        model=model,
        tool_registry=registry,
        tool_bindings=bindings,
        max_tool_rounds=dependencies["agent_definition"].tool_policy["max_tool_rounds"],
        max_tool_calls_per_round=dependencies["agent_definition"].tool_policy[
            "max_tool_calls_per_round"
        ],
    )


def _index_environment_agent(
    model: Any, dependencies: Mapping[str, Any]
) -> IndexEnvironmentAnalystAgent:
    """按原版模式在 Agent 节点内调用综合大盘取数函数。"""

    fetch_report = (
        demo_index_environment_report
        if dependencies.get("mode") == "demo"
        else partial(fetch_index_environment_report, database=dependencies.get("database"))
    )
    return IndexEnvironmentAnalystAgent(
        model=model,
        fetch_report=fetch_report,
    )


def _sector_agent(model: Any, dependencies: Mapping[str, Any]) -> SectorAnalystAgent:
    """按原版模式在 Agent 节点内调用综合板块取数函数。"""

    fetch_report = demo_sector_report if dependencies.get("mode") == "demo" else fetch_sector_report
    return SectorAnalystAgent(
        model=model,
        fetch_report=fetch_report,
    )


def _news_agent(model: Any, dependencies: Mapping[str, Any]) -> NewsAnalystAgent:
    tools = load_demo_news_tools() if dependencies.get("mode") == "demo" else load_news_tools(dependencies.get("database"))
    registry = ResearchToolRegistry(tools)
    bindings = ResearchToolBindings({NEWS_ANALYST_ID: [tool.tool_id for tool in tools]})
    return NewsAnalystAgent(
        model=model,
        database=dependencies.get("database"),
        tool_registry=registry,
        tool_bindings=bindings,
        max_tool_rounds=dependencies["agent_definition"].tool_policy["max_tool_rounds"],
    )


def _social_agent(model: Any, dependencies: Mapping[str, Any]) -> SocialMediaAnalystAgent:
    tool = (load_demo_social_tool() if dependencies.get("mode") == "demo"
            else load_social_tool(dependencies.get("database")))
    registry = ResearchToolRegistry([tool])
    bindings = ResearchToolBindings({SOCIAL_ANALYST_ID: [tool.tool_id]})
    return SocialMediaAnalystAgent(
        model=model,
        database=dependencies.get("database"),
        tool_registry=registry,
        tool_bindings=bindings,
        max_tool_rounds=dependencies["agent_definition"].tool_policy["max_tool_rounds"],
    )


def _bull_researcher_agent(model: Any, _dependencies: Mapping[str, Any]) -> BullResearcherAgent:
    """创建不绑定取数工具、只消费上游报告的乐观情景研究员。"""

    return BullResearcherAgent(model=model, agent_id=BULL_RESEARCHER_ID)


def _bear_researcher_agent(model: Any, _dependencies: Mapping[str, Any]) -> BearResearcherAgent:
    """创建不绑定取数工具、只消费上游报告的审慎情景研究员。"""

    return BearResearcherAgent(model=model, agent_id=BEAR_RESEARCHER_ID)


def _scripted_market_model(tool_id: str) -> ScriptedToolCallingModel:
    return ScriptedToolCallingModel(
        tool_name=tool_id,
        tool_arguments={
            "ticker": "600519",
            "start_date": "2026-11-29",
            "end_date": "2026-11-29",
        },
    )


def _scripted_fundamentals_model(tool_id: str) -> ScriptedToolCallingModel:
    return ScriptedToolCallingModel(
        tool_name=tool_id,
        tool_arguments=DEMO_REQUEST.model_dump(mode="json"),
        render_report=render_sample_report,
    )


def _scripted_index_environment_model() -> ScriptedReportModel:
    return ScriptedReportModel(
        "# 大盘环境研究报告\n\n## 一、数据可用性说明\n\n固定样例数据，仅用于验证节点内取数到成稿的交接。\n\n"
        "## 七、综合评估（研究口径）\n\n本报告不代表实时市场判断。"
    )


def _scripted_bull_researcher_model() -> ScriptedReportModel:
    """为离线单角色演示返回一份固定研究员报告。"""

    return ScriptedReportModel(
        "## 核心主张\n\n固定样例仅演示乐观情景论证的结构。\n\n"
        "## 支撑证据\n\n需要结合已提供的分析师报告逐项核实。\n\n"
        "## 对相反观点的回应\n\n首轮尚未收到审慎方报告。\n\n"
        "## 成立前提\n\n后续公开信息继续支持当前论证前提。\n\n"
        "## 后续观察信号\n\n继续观察已提供报告中的相关事实。"
    )


def _scripted_bear_researcher_model() -> ScriptedReportModel:
    """为离线单角色演示返回一份固定审慎研究论证。"""

    return ScriptedReportModel(
        "## 核心主张\n\n固定样例仅演示审慎情景论证的结构。\n\n"
        "## 主要担忧\n\n仍需区分已观察到的负面事实与尚未取得的数据。\n\n"
        "## 对乐观观点的回应\n\n首轮尚未收到乐观方发言，当前只能检视上游材料中的积极表述。\n\n"
        "## 判断转弱前提\n\n若后续资料显示现有前提不成立，审慎判断需要进一步收窄。\n\n"
        "## 后续观察信号\n\n跟踪已提供报告所列的待验证信息。"
    )


def _scripted_sector_model() -> ScriptedReportModel:
    return ScriptedReportModel(
        "# 板块研究报告\n\n## 数据获取结果\n\n固定样例数据，仅用于验证节点内取数到成稿的交接。\n\n"
        "## 综合评估\n\n本报告不代表实时行业判断。"
    )


def _scripted_news_model(_tool_id: str) -> ScriptedToolCallingModel:
    """离线演示先获取标题；本地固定样例不模拟可选明细阶段。"""

    def tool_arguments(messages):
        prompt = "\n".join(str(message.content) for message in messages)
        ticker_match = re.search(r"(?:股票代码|ticker)[^A-Z0-9]{0,8}([A-Z0-9.]{1,24})", prompt, re.IGNORECASE)
        date_match = re.search(r"(?:分析日期|curr_date)[^0-9]{0,12}(20\d{2}-\d{2}-\d{2})", prompt)
        return {
            "ticker": ticker_match.group(1) if ticker_match else "600519",
            "curr_date": date_match.group(1) if date_match else "2026-12-12",
            "limit": 12,
        }

    return ScriptedToolCallingModel(
        tool_name="get_stock_news_headlines_unified",
        tool_arguments=tool_arguments,
        render_report=lambda evidence: (
            "## 新闻研究报告（固定样例）\n\n"
            "### 一、最新新闻汇总\n\n"
            f"以下为标题阶段的演示证据：\n\n{evidence[:500]}\n\n"
            "### 二、新闻影响分析\n\n已由独立明细工具返回固定演示内容；该内容不代表真实新闻。\n\n"
            "### 三、市场情绪评估\n\n固定样例不代表实时情绪。\n\n"
            "### 四、分析观点\n\n结论受标题证据边界约束。"
        ),
    )


def create_agent_registry(*, mode: str, recover_risk: bool = False) -> ResearchAgentRegistry:
    """构建固定 Agent 清单，并绑定 live/demo 的依赖装配策略。"""

    if mode not in {"live", "demo"}:
        raise ValueError(f"未知研究 Agent 装配模式：{mode}")

    def builder(agent_builder, scripted_model_builder, agent_id, schema, output_schema,
                prompt_snapshot_id, execution_strategy, tool_ids,
                user_selectable=True, **policy):
        resolved_tool_ids = (tool_ids,) if isinstance(tool_ids, str) else tuple(tool_ids)
        def build(model, dependencies):
            if model is None:
                if mode != "demo":
                    raise ValueError(f"live 模式必须为 {agent_id} 提供模型")
                model_instance = (
                    scripted_model_builder(resolved_tool_ids[0])
                    if resolved_tool_ids else scripted_model_builder()
                )
            else:
                model_instance = model
            return agent_builder(model_instance, {**dependencies, "mode": mode})
        return AgentDefinition(
            agent_id=agent_id,
            stage="parallel_evidence",
            role_type=agent_id.removeprefix("research_").removesuffix("_analyst"),
            input_schema=schema,
            output_schema=output_schema,
            prompt_snapshot_id=prompt_snapshot_id,
            execution_strategy=execution_strategy,
            tool_ids=resolved_tool_ids,
            tool_policy=policy,
            required=False,
            user_selectable=user_selectable,
            builder=build,
            node_adapter=DEFAULT_NODE_ADAPTERS.get(_NODE_ADAPTER_KEYS.get(agent_id, "")),
        )

    def extension(role, model, dependencies):
        return ExtensionAnalyst(role, model, dependencies.get("database"), demo=mode == "demo")

    def scripted_extension(tool_id):
        def arguments(messages):
            prompt = messages[-1].content
            symbol = re.search(r"股票代码：(\d{6})", prompt).group(1)
            day = re.search(r"分析日期：([\d-]+)", prompt).group(1)
            return {"ticker": symbol, "trade_date": day}
        return ScriptedToolCallingModel(tool_name=tool_id, tool_arguments=arguments,
                                       render_report=lambda _: "固定样例，仅验证扩展分析师的消息交接。")

    analyst_definitions = (
        *(builder(partial(extension, role), scripted_extension, f"research_{role}_analyst",
                  FundamentalsRequest, ExtensionOutput, SNAPSHOTS[role], "tool_evidence_then_report",
                  tools, user_selectable=False, max_tool_rounds=1)
          for role, tools in (("chip", (CHIP_TOOL,)), ("valuation", VALUATION_TOOLS))),
        builder(
            _market_agent,
            _scripted_market_model,
            MARKET_ANALYST_ID,
            MarketAnalystInput,
            MarketAnalystOutput,
            "market_analyst_v2_neutral_v14",
            "tool_evidence_then_report",
            "get_stock_market_data_unified",
            max_tool_rounds=3,
            max_tool_calls_per_round=None,
        ),
        builder(
            _fundamentals_agent,
            _scripted_fundamentals_model,
            FUNDAMENTALS_ANALYST_ID,
            FundamentalsRequest,
            FundamentalsAnalystOutput,
            "fundamentals_analyst_v2_neutral_v21",
            "single_tool_evidence_then_report",
            "get_fundamentals_evidence",
            max_tool_rounds=2,
            max_tool_calls_per_round=1,
        ),
        builder(
            _index_environment_agent,
            _scripted_index_environment_model,
            INDEX_ENVIRONMENT_ANALYST_ID,
            IndexEnvironmentRequest,
            IndexEnvironmentAnalystOutput,
            "index_analyst_v2_neutral_v19",
            "self_contained_data_then_report",
            (),
            user_selectable=True,
        ),
        builder(
            _sector_agent,
            _scripted_sector_model,
            SECTOR_ANALYST_ID,
            SectorRequest,
            SectorAnalystOutput,
            "sector_analyst_v2_neutral_v9",
            "self_contained_data_then_report",
            (),
        ),
        builder(
            _news_agent,
            _scripted_news_model,
            NEWS_ANALYST_ID,
            NewsRequest,
            NewsAnalystOutput,
            "news_analyst_v2_neutral_v7",
            "two_stage_headlines_then_optional_details",
            NEWS_TOOL_IDS,
            max_tool_rounds=3,
            max_tool_calls_per_round=1,
        ),
        builder(
            _social_agent,
            lambda tool_id: ScriptedToolCallingModel(
                tool_name=tool_id,
                tool_arguments=lambda messages: {
                    "ticker": "600519",
                    "curr_date": re.search(
                        r"(?:分析日期|current_date)[^0-9]{0,12}(20\d{2}-\d{2}-\d{2})",
                        "\n".join(str(message.content) for message in messages),
                    ).group(1),
                },
                render_report=lambda _evidence: (
                    "## 情绪方向与热度\n\n固定演示证据，仅用于验证工具往返。\n\n"
                    "## 对整体研究结论的影响\n\n演示数据不代表真实市场判断。"
                ),
            ),
            SOCIAL_ANALYST_ID,
            SocialRequest,
            SocialAnalystOutput,
            "social_analyst_v2_neutral_v9",
            "single_tool_evidence_then_report",
            SOCIAL_TOOL_ID,
            max_tool_rounds=2,
            max_tool_calls_per_round=1,
        ),
    )

    def build_bull_researcher(model, _dependencies):
        if model is None:
            if mode != "demo":
                raise ValueError(f"live 模式必须为 {BULL_RESEARCHER_ID} 提供模型")
            model_instance = _scripted_bull_researcher_model()
        else:
            model_instance = model
        return _bull_researcher_agent(model_instance, {})

    bull_researcher_definition = AgentDefinition(
        agent_id=BULL_RESEARCHER_ID,
        stage="investment_debate",
        role_type="optimistic_researcher",
        input_schema=BullResearcherInput,
        output_schema=BullResearcherOutput,
        prompt_snapshot_id="bull_researcher_v2_neutral_v12",
        execution_strategy="read_reports_then_write_argument",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_bull_researcher,
    )

    def build_bear_researcher(model, _dependencies):
        if model is None:
            if mode != "demo":
                raise ValueError(f"live 模式必须为 {BEAR_RESEARCHER_ID} 提供模型")
            model_instance = _scripted_bear_researcher_model()
        else:
            model_instance = model
        return _bear_researcher_agent(model_instance, {})

    bear_researcher_definition = AgentDefinition(
        agent_id=BEAR_RESEARCHER_ID,
        stage="investment_debate",
        role_type="cautious_researcher",
        input_schema=BearResearcherInput,
        output_schema=BearResearcherOutput,
        prompt_snapshot_id="bear_researcher_v2_neutral_v12",
        execution_strategy="read_reports_then_write_argument",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_bear_researcher,
    )
    def build_manager(model, _dependencies):
        if model is None and mode == "demo":
            model = ScriptedReportModel(
                '{"analysis_view":"中性","confidence":0,"risk_score":0,'
                '"summary":"固定样例仅验证输出格式","reasoning":"样例评分不代表真实研究判断"}'
            )
        return ResearchManagerAgent(model=model)

    manager = AgentDefinition(
        agent_id=RESEARCH_MANAGER_ID,
        stage="research_decision",
        role_type="research_manager",
        input_schema=ResearchManagerInput,
        output_schema=ManagerRun,
        prompt_snapshot_id=MANAGER_PROMPT_ID,
        execution_strategy="review_reports_then_decide",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_manager,
    )

    def build_risk_manager(model, _dependencies):
        if model is None and mode == "demo":
            model = ScriptedReportModel(
                '{"risk_level":"中","risk_score":0.5,"reasoning":"固定样例仅验证风险评估输出交接",'
                '"key_risks":["样例不代表真实风险结论"],"risk_control":"补齐证据后复核",'
                '"investment_adjustment":"中性","final_trade_decision":{"action":"中性",'
                '"confidence":0.5,"reasoning":"固定样例","summary":"固定样例","risk_warning":"固定样例"}}'
            )
        return RiskManagerAgent(model=model)

    risk_manager = AgentDefinition(
        agent_id=RISK_MANAGER_ID,
        stage="risk_assessment",
        role_type="risk_manager",
        input_schema=RiskAssessmentInput,
        output_schema=RiskAssessmentRun,
        prompt_snapshot_id="risk_manager_v2_neutral_v13",
        execution_strategy="review_risk_reports_then_assess",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_risk_manager,
    )

    def build_final_brief(model, _dependencies):
        if model is None and mode == "demo":
            model = ScriptedReportModel(
                "## 一句话结论\n固定样例，仅验证整合员交接。\n"
                "## 为什么这么看\n本段不代表真实研究判断。\n"
                "## 当前判断的限制\n固定样例不构成证据。\n"
                "## 后续关注\n补充真实研究材料后复核。"
            )
        return FinalBriefAgent(model=model)

    final_brief = AgentDefinition(
        agent_id=FINAL_BRIEF_ID,
        stage="final_synthesis",
        role_type="final_brief",
        input_schema=FinalBriefInput,
        output_schema=FinalBriefOutput,
        prompt_snapshot_id=FINAL_BRIEF_PROMPT_ID,
        execution_strategy="integrate_available_research_then_write_brief",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_final_brief,
    )

    def build_risky(model, _dependencies):
        if model is None and mode == "demo":
            model = ScriptedReportModel(
                "## 情景结论\n固定样例，暂不上修。\n## 主要支撑证据\n仅有当前材料。\n"
                "## 脆弱点与约束\n改善持续性待验证。\n## 继续验证的公开信号\n关注后续财报。"
            )
        return RiskyAnalystAgent(model=model, recover=recover_risk)

    risky = AgentDefinition(
        agent_id=RISKY_ANALYST_ID,
        stage="risk_research",
        role_type="risky_analyst",
        input_schema=RiskHandoff,
        output_schema=RiskyAnalystOutput,
        prompt_snapshot_id=RISKY_PROMPT_ID,
        execution_strategy="review_upside_conditions",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_risky,
    )

    def build_safe(model, _dependencies):
        if model is None and mode == "demo":
            from ..examples.scripted_model import ScriptedSafeModel

            model = ScriptedSafeModel()
        return SafeAnalystAgent(model=model, recover=recover_risk)

    safe = AgentDefinition(
        agent_id=SAFE_ANALYST_ID,
        stage="risk_research",
        role_type="safe_analyst",
        input_schema=RiskHandoff,
        output_schema=SafeAnalystOutput,
        prompt_snapshot_id=SAFE_PROMPT_ID,
        execution_strategy="review_invalidation_conditions",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_safe,
    )

    def build_neutral(model, _dependencies):
        if model is None and mode == "demo":
            from ..examples.scripted_model import ScriptedNeutralModel

            model = ScriptedNeutralModel()
        return NeutralAnalystAgent(model=model, recover=recover_risk)

    neutral = AgentDefinition(
        agent_id=NEUTRAL_ANALYST_ID,
        stage="risk_research",
        role_type="neutral_analyst",
        input_schema=RiskHandoff,
        output_schema=NeutralAnalystOutput,
        prompt_snapshot_id=NEUTRAL_PROMPT_ID,
        execution_strategy="weigh_scenario_evidence",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_neutral,
    )

    def build_risk_self_debate(model, _dependencies):
        if model is None and mode == "demo":
            from ..examples.scripted_model import ScriptedSelfDebateModel

            model = ScriptedSelfDebateModel()
        return RiskSelfDebateAgent(model=model, recover=recover_risk)

    risk_self_debate = AgentDefinition(
        agent_id=RISK_SELF_DEBATE_ID,
        stage="risk_research",
        role_type="risk_self_debate",
        input_schema=RiskHandoff,
        output_schema=RiskSelfDebateOutput,
        prompt_snapshot_id=SELF_DEBATE_PROMPT_ID,
        execution_strategy="single_response_three_role_review",
        tool_ids=(),
        tool_policy={},
        required=True,
        user_selectable=False,
        builder=build_risk_self_debate,
    )
    return ResearchAgentRegistry((
        *analyst_definitions, bull_researcher_definition, bear_researcher_definition,
        manager, risk_manager, final_brief, risky, safe, neutral, risk_self_debate,
    ))
