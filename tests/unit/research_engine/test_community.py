import mongomock
import pytest

from research_engine.prompts import registry as reg
from research_engine.prompts.community import community_bundle
from research_engine.prompts.template_snapshot import matches_contract
from research_engine.workflow.models import ResearchRequest
from research_engine.persistence.research_tasks import run_research_task
from backend.app.services.task_executor import build_demo_research_engine, OPENING_NODES, RISK_NODES


@pytest.mark.parametrize("mode", [False, True])
def test_empty_database_without_reference_files(monkeypatch, tmp_path, mode):
    monkeypatch.setattr(reg.get_settings(), "PROMPT_BOOTSTRAP_PROFILE", "community")
    monkeypatch.setattr(reg, "ROOT", tmp_path)
    db = mongomock.MongoClient().test
    engine = build_demo_research_engine(
        researcher_models=dict.fromkeys(OPENING_NODES), with_manager=True,
        risk_models=dict.fromkeys(RISK_NODES), with_risk_manager=True, with_final_brief=True,
    )
    result = run_research_task(db, engine, ResearchRequest(
        symbol="600519", analysis_date="2026-11-29", risk_self_debate=mode,
    ))
    assert result.status == "completed", result.errors
    assert result.trader_investment_plan
    assert db.research_tasks.find_one()["prompt_revision"] == reg.digest(community_bundle())
