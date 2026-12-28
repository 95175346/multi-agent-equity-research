"""样例模式的装配入口：先建工具和 Agent，再创建 Engine。"""

from ..agents.factory import ResearchAgentFactory
from ..tools.identifiers import (
    FUNDAMENTALS_ANALYST_ID,
    BULL_RESEARCHER_ID,
    BEAR_RESEARCHER_ID,
    INDEX_ENVIRONMENT_ANALYST_ID,
    MARKET_ANALYST_ID,
    NEWS_ANALYST_ID,
    SECTOR_ANALYST_ID,
    SOCIAL_ANALYST_ID,
)
from ..workflow.engine import MarketWorkflowEngine, ResearchWorkflowEngine
from ..workflow.models import ANALYST_NAMES
from .model_client import create_research_chat_model, describe_model_settings
from .agent_definitions import create_agent_registry
from .opening import (
    assemble_final_brief,
    assemble_manager,
    assemble_opening,
    assemble_risk,
    assemble_self_debate,
    assemble_risk_manager,
)


def _factory() -> ResearchAgentFactory:
    return ResearchAgentFactory(create_agent_registry(mode="demo"))


def build_demo_market_agent(model=None):
    """装配可在市场单节点图或并行图中使用的固定样例 Agent。"""

    return _factory().create(MARKET_ANALYST_ID, model)


def build_demo_engine() -> MarketWorkflowEngine:
    """创建固定行情样例、确定性模型和研究版工具循环。"""
    agent = build_demo_market_agent()
    return MarketWorkflowEngine(market_analyst=agent)


def build_market_engine(model_name: str) -> MarketWorkflowEngine:
    """创建使用项目模型连接配置和固定行情工具的研究 Engine。"""

    model = create_research_chat_model(model_name)
    agent = _factory().create(MARKET_ANALYST_ID, model)
    model_settings = describe_model_settings(model)
    return MarketWorkflowEngine(market_analyst=agent, model_settings=model_settings)


def build_demo_fundamentals_agent(model=None):
    return _factory().create(FUNDAMENTALS_ANALYST_ID, model)


def build_demo_bull_researcher_agent(model=None):
    """经研究注册表和 Factory 装配乐观研究员。"""

    return _factory().create(BULL_RESEARCHER_ID, model)


def build_demo_bear_researcher_agent(model=None):
    """经研究注册表和 Factory 装配审慎研究员。"""

    return _factory().create(BEAR_RESEARCHER_ID, model)


def build_demo_index_environment_agent(model=None):
    """通过确定性模型演示大盘 Agent 的绑定与取证消息往返。"""

    return _factory().create(INDEX_ENVIRONMENT_ANALYST_ID, model)


def build_demo_research_engine(
    *,
    enabled_analysts: tuple[str, ...] = ANALYST_NAMES,
    models: dict | None = None,
    researcher_models: dict | None = None,
    with_manager: bool = False,
    manager_model=None,
    risk_models: dict | None = None,
    risk_self_debate_model=None,
    with_risk_manager: bool = False,
    risk_manager_model=None,
    with_final_brief: bool = False,
    final_brief_model=None,
) -> ResearchWorkflowEngine:
    models = models or {}
    registry = create_agent_registry(mode="demo", recover_risk=True)
    factory = ResearchAgentFactory(registry)
    agent_ids = {
        "market_analyst": MARKET_ANALYST_ID,
        "fundamentals_analyst": FUNDAMENTALS_ANALYST_ID,
        "index_analyst": INDEX_ENVIRONMENT_ANALYST_ID,
        "sector_analyst": SECTOR_ANALYST_ID,
        "news_analyst": NEWS_ANALYST_ID,
        "social_analyst": SOCIAL_ANALYST_ID,
        "chip_analyst": "research_chip_analyst",
        "valuation_analyst": "research_valuation_analyst",
    }
    # 这三张表与 live 装配含义相同：Agent 实例、节点输入输出适配规则、模型配置摘要。
    analysts = {}
    node_adapters = {}
    model_settings = {}

    # 样例模式也只创建本次启用的分析师；未传入真实模型时由注册定义提供脚本模型。
    for name in enabled_analysts:
        model = models.get(name)
        try:
            agent_id = agent_ids[name]
        except KeyError as exc:
            raise ValueError(f"不支持的研究分析师：{name}") from exc
        analysts[name] = factory.create(agent_id, model)
        node_adapters[name] = registry.get(agent_id).node_adapter
        if name in models:
            model_settings[name] = describe_model_settings(model)
        else:
            model_settings[name] = {"mode": "scripted"}
    researchers = assemble_opening(factory, researcher_models, model_settings)
    if with_manager and researchers is None:
        raise ValueError("研究经理需要同时启用多空研究员")
    manager = assemble_manager(factory, with_manager, manager_model, model_settings)
    risk_analysts = assemble_risk(factory, risk_models, model_settings, has_manager=manager is not None)
    risk_self_debate = None
    if risk_analysts is not None:
        # 深度/全面默认使用单节点。未单独配置时沿用高弹性方的模型配置。
        if risk_self_debate_model is None:
            risk_self_debate_model = risk_models["risky_analyst"]
        risk_self_debate = assemble_self_debate(factory, risk_self_debate_model, model_settings)
    risk_manager = assemble_risk_manager(factory, with_risk_manager, risk_manager_model, model_settings)
    if with_final_brief and risk_manager is None:
        raise ValueError("研究整合员需要先启用风险评估师")
    final_brief = assemble_final_brief(factory, with_final_brief, final_brief_model, model_settings)
    return ResearchWorkflowEngine(
        analysts=analysts,
        researchers=researchers,
        manager=manager,
        risk_analysts=risk_analysts,
        risk_self_debate=risk_self_debate,
        risk_manager=risk_manager,
        final_brief=final_brief,
        model_settings=model_settings,
        node_adapters=node_adapters,
    )
