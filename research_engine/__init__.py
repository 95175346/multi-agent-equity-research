"""独立的单股多智能体研究代码。"""

from .agents.market import MarketAnalystAgent
from .agents.bull_researcher import BullResearcherAgent
from .agents.bear_researcher import BearResearcherAgent
from .assembly.model_client import create_research_chat_model
from .schemas.market import MarketEvidence
from .workflow.models import MarketResearchRequest, MarketResearchResult
from .assembly.demo import build_demo_engine, build_market_engine
from .workflow.builder import MarketWorkflowBuilder
from .workflow.engine import MarketWorkflowEngine
from .workflow.models import ResearchRequest, ResearchResult
from .workflow.builder import ResearchWorkflowBuilder
from .workflow.engine import ResearchWorkflowEngine
from .assembly.demo import build_demo_research_engine
from .assembly.live import build_live_research_engine

__all__ = [
    "MarketEvidence",
    "MarketAnalystAgent",
    "BullResearcherAgent",
    "BearResearcherAgent",
    "MarketResearchRequest",
    "MarketResearchResult",
    "MarketWorkflowBuilder",
    "MarketWorkflowEngine",
    "build_demo_engine",
    "build_market_engine",
    "create_research_chat_model",
    "ResearchRequest",
    "ResearchResult",
    "ResearchWorkflowBuilder",
    "ResearchWorkflowEngine",
    "build_demo_research_engine",
    "build_live_research_engine",
]
