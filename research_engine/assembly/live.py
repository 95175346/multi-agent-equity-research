"""真实数据模式的装配入口，复用连接配置，不调用原版工作流。"""

from functools import partial
import logging

from pymongo.database import Database

from ..agents.factory import ResearchAgentFactory
from ..data.mongo_market import DEFAULT_LOOKBACK_DAYS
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
from .model_client import create_reflection_chat_model, describe_model_settings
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
    return ResearchAgentFactory(create_agent_registry(mode="live"))


def build_live_market_agent(
    database: Database,
    model,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> object:
    return _factory().create(
        MARKET_ANALYST_ID,
        model,
        dependencies={"database": database, "lookback_days": lookback_days},
    )


def build_live_fundamentals_agent(database: Database, model) -> object:
    return _factory().create(FUNDAMENTALS_ANALYST_ID, model, dependencies={"database": database})


def build_live_bull_researcher_agent(model) -> object:
    """经研究注册表和 Factory 装配使用真实模型的乐观研究员。"""

    return _factory().create(BULL_RESEARCHER_ID, model)


def build_live_bear_researcher_agent(model) -> object:
    """经研究注册表和 Factory 装配使用真实模型的审慎研究员。"""

    return _factory().create(BEAR_RESEARCHER_ID, model)


def build_live_index_environment_agent(model) -> object:
    """创建大盘环境 Agent；节点内先综合取数，再请求模型成稿。"""

    return _factory().create(INDEX_ENVIRONMENT_ANALYST_ID, model)


def build_live_market_engine(
    database: Database,
    model,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> MarketWorkflowEngine:
    agent = build_live_market_agent(database, model, lookback_days=lookback_days)
    model_settings = describe_model_settings(model)
    return MarketWorkflowEngine(market_analyst=agent, model_settings=model_settings)


def build_live_research_engine(
    database: Database,
    *,
    models: dict,
    researcher_models: dict | None = None,
    with_manager: bool = False,
    manager_model=None,
    risk_models: dict | None = None,
    risk_self_debate_model=None,
    with_risk_manager: bool = False,
    risk_manager_model=None,
    with_final_brief: bool = False,
    final_brief_model=None,
    memory_owner: str | None = None,
    enabled_analysts: tuple[str, ...] = ANALYST_NAMES,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
) -> ResearchWorkflowEngine:
    missing = [name for name in enabled_analysts if name not in models]
    if missing:
        raise ValueError(f"启用的分析师缺少模型：{', '.join(missing)}")
    registry = create_agent_registry(mode="live", recover_risk=True)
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
    # 下面三张表都以工作流中的分析师名称为键，供 Engine 运行时按节点名称查找。
    # analysts 保存真正执行分析的 Agent；node_adapters 负责转换 State 与 Agent 的输入输出；
    # model_settings 保存模型配置摘要，最终会写入研究结果，便于查看本次任务用了什么模型。
    analysts = {}
    node_adapters = {}
    model_settings = {}

    # 只装配本次启用的角色，因此未选择的分析师不会创建 Agent，也不会进入图。
    for name in enabled_analysts:
        model = models[name]
        agent_id = agent_ids.get(name)
        if agent_id is None:
            raise ValueError(f"不支持的分析师：{name}")

        # 两个角色共享数据库；目前只有市场工具还需要指定行情回看天数。
        dependencies = {"database": database}
        if name == "market_analyst":
            dependencies["lookback_days"] = lookback_days

        # Factory 根据 agent_id 找注册定义，再调用对应角色的 builder 创建 Agent。
        agent = factory.create(agent_id, model, dependencies=dependencies)
        analysts[name] = agent

        # 注册定义同时提供节点适配器，保证图节点知道如何构造该 Agent 的输入和结果。
        node_adapters[name] = registry.get(agent_id).node_adapter
        model_settings[name] = describe_model_settings(model)

    researchers = assemble_opening(factory, researcher_models, model_settings)
    if with_manager and researchers is None:
        raise ValueError("研究经理需要同时启用多空研究员")
    manager = assemble_manager(factory, with_manager, manager_model, model_settings)
    if researchers and memory_owner:
        from ..debate.lessons import ResearcherMemory
        from ..debate.manager_memory import ManagerMemory

        try:
            from ..debate.memory_store import build_research_memory_service
            memory_service = build_research_memory_service(database)
        except Exception as exc:
            logging.getLogger(__name__).warning("研究经验初始化失败 type=%s", type(exc).__name__)
            memory_service = None
        reflection_model = None
        if memory_service is not None:
            try:
                reflection_model = create_reflection_chat_model(database)
            except Exception as exc:
                logging.getLogger(__name__).warning("反思模型初始化失败 type=%s", type(exc).__name__)
            if reflection_model is not None:
                model_settings["reflection"] = describe_model_settings(reflection_model)
        # 研究员照常使用各自的模型，反思使用单独装配的客户端。
        for name, agent in researchers.items():
            memory = ResearcherMemory(memory_service, reflection_model, memory_owner, name)
            researchers[name] = partial(memory.run, agent)
        if manager is not None:
            # 共用向量服务，角色和查询策略独立。未启用记忆时仍直接调用经理。
            memory = ManagerMemory(memory_service, memory_owner, reflection_model)
            manager = partial(memory.run, manager)
    # 把已创建的 Agent 及其适配规则交给 Engine；此处完成装配，还没有开始运行图。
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
