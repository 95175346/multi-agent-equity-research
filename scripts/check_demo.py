"""Submit a single demo task through the local frontend proxy. Never run against live mode."""
import os
import time
import httpx


def check(client):
    def read(path):
        return client.get(path).raise_for_status().json()["data"]

    meta = read("/api/research/meta")
    if meta.get("demo_mode") is not True:
        raise RuntimeError("Expected a demo server. No task submitted.")
    args = {**meta["demo_fixture"], "model": "qwen-flash", "research_depth": "标准",
            "enabled_analysts": ["market_analyst", "fundamentals_analyst"],
            "with_researchers": True, "with_manager": True, "with_risk": True,
            "with_final_brief": True}
    task_id = client.post("/api/research/tasks", json=args).raise_for_status().json()["data"]["task_id"]
    print("Submitted", task_id, flush=True)
    url = "/api/research/tasks/" + task_id
    archive = "/api/research/reports/" + task_id
    for _ in range(90):
        task = read(url)
        if task["status"] not in {"running", "queued", "pending"}:
            break
        time.sleep(1)
    if task["status"] != "completed":
        raise RuntimeError((task["status"], task.get("node_status")))
    nodes = task["node_status"]
    for key in ("market_analyst", "fundamentals_analyst", "bull_researcher", "bear_researcher",
                "research_manager", "risk_handoff", "neutral_analyst", "risk_assessment", "final_brief"):
        if nodes.get(key) != "completed":
            raise RuntimeError(key)
    for _ in range(20):
        response = client.get(archive)
        if response.status_code != 404:
            break
        time.sleep(.25)
    detail = response.raise_for_status().json()["data"]
    brief = task["trader_investment_plan"]
    if not brief or detail["trader_investment_plan"] != brief or task["reports"] != detail["reports"]:
        raise RuntimeError("Archive diverged from task")
    if not task.get("prompt_revision") or detail.get("prompt_revision") != task["prompt_revision"]:
        raise RuntimeError("Template version mismatch")
    if client.get(url + "/reports/final_brief/download").raise_for_status().text != brief:
        raise RuntimeError("Brief download mismatch")
    if brief not in client.get(archive + "?download=true").raise_for_status().text:
        raise RuntimeError("Archive download mismatch")
    print("Verified", len(task["reports"]), "reports, version", task["prompt_revision"])


if __name__ == "__main__":
    with httpx.Client(base_url="http://127.0.0.1:3016", trust_env=False, timeout=10,
                      headers={"X-API-Key": os.getenv("RESEARCH_API_KEY", "")}) as client:
        check(client)
