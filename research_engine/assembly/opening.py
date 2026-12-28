"""按研究阶段单独装配两位研究员，不占用前端的分析师选择名单。"""

from ..agents.factory import ResearchAgentFactory
from ..debate.opening import OPENING_NODES
from ..tools.identifiers import BEAR_RESEARCHER_ID, BULL_RESEARCHER_ID, RESEARCH_MANAGER_ID, RISK_MANAGER_ID
from ..tools.identifiers import (
    FINAL_BRIEF_ID,
    NEUTRAL_ANALYST_ID,
    RISK_SELF_DEBATE_ID,
    RISKY_ANALYST_ID,
    SAFE_ANALYST_ID,
)
from .model_client import describe_model_settings, expand_thinking_budget


def assemble_opening(factory: ResearchAgentFactory, models: dict | None, settings: dict):
    """None 保留纯分析师流程。脚本模式可显式传入两个空模型，由注册定义补齐。"""
    if models is None:
        return None
    if set(models) != set(OPENING_NODES):
        raise ValueError("首轮必须同时提供 bull_researcher 和 bear_researcher 的模型配置")

    ids = {"bull_researcher": BULL_RESEARCHER_ID, "bear_researcher": BEAR_RESEARCHER_ID}
    agents = {}
    for name, agent_id in ids.items():
        # 首轮和后续轮次共用这两位研究员，推理和发言正文共用输出额度。
        model = expand_thinking_budget(models[name])
        agents[name] = factory.create(agent_id, model)
        settings[name] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agents


def assemble_manager(factory, enabled: bool, model, settings: dict):
    """独立开关保留仅运行讨论的入口，demo 允许使用注册表中的固定裁决。"""
    if not enabled:
        if model is not None:
            raise ValueError("传入经理模型时必须启用 with_manager")
        return None
    # 装配时即采用首答预算并记录实际值。
    model = expand_thinking_budget(model)
    agent = factory.create(RESEARCH_MANAGER_ID, model)
    settings["research_manager"] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agent


def assemble_risk(factory: ResearchAgentFactory, models: dict | None, settings: dict, *, has_manager: bool):
    """显式提供三位角色的配置才启用风险讨论，原有研究入口默认停在经理。"""
    if models is None:
        return None
    ids = {"risky_analyst": RISKY_ANALYST_ID, "safe_analyst": SAFE_ANALYST_ID,
           "neutral_analyst": NEUTRAL_ANALYST_ID}
    if not has_manager or set(models) != set(ids):
        raise ValueError("串行风险讨论需要研究经理和三位风险分析师")
    agents = {}
    for name, agent_id in ids.items():
        model = expand_thinking_budget(models[name])
        agents[name] = factory.create(agent_id, model)
        settings[name] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agents


def assemble_self_debate(factory: ResearchAgentFactory, model, settings: dict):
    """创建单节点三视角 Agent。模型由调用方显式提供，demo 由注册定义回落样例。"""
    model = expand_thinking_budget(model)
    agent = factory.create(RISK_SELF_DEBATE_ID, model)
    settings["risk_self_debate"] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agent


def assemble_risk_manager(factory: ResearchAgentFactory, enabled: bool, model, settings: dict):
    if not enabled:
        if model is not None:
            raise ValueError("传入风险评估师模型时必须启用 with_risk_manager")
        return None
    model = expand_thinking_budget(model)
    agent = factory.create(RISK_MANAGER_ID, model)
    settings["risk_manager"] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agent


def assemble_final_brief(factory: ResearchAgentFactory, enabled: bool, model, settings: dict):
    if not enabled:
        if model is not None:
            raise ValueError("传入整合员模型时必须启用 with_final_brief")
        return None
    agent = factory.create(FINAL_BRIEF_ID, model)
    settings["final_brief"] = describe_model_settings(model) if model is not None else {"mode": "scripted"}
    return agent
