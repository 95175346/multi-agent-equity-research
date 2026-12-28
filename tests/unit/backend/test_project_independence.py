import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
RUNTIME_DIRECTORIES = ("research_engine", "backend", "worker", "scripts", "evals")
FORBIDDEN_NAMES = ("reproduction", "Reproduction", "复现", "REPRO_", "qa:")


def _runtime_files():
    for directory in RUNTIME_DIRECTORIES:
        yield from (ROOT / directory).rglob("*.py")


def test_runtime_source_has_no_legacy_names_or_original_imports():
    for path in _runtime_files():
        text = path.read_text(encoding="utf-8")
        for token in FORBIDDEN_NAMES:
            assert token not in text, f"{path.relative_to(ROOT)} contains {token!r}"
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                assert not module.startswith(("app.", "core.", "tradingagents.")), (
                    f"{path.relative_to(ROOT)} imports protected original module {module}"
                )
                assert module not in {"app", "core", "tradingagents"}, (
                    f"{path.relative_to(ROOT)} imports protected original package {module}"
                )


def test_external_contracts_use_product_namespace():
    from research_engine.persistence.reports import ARCHIVES
    from research_engine.persistence.research_tasks import RESEARCH_COLLECTION
    from backend.app.services.queue import FAILED_KEY, LEASES_KEY, READY_KEY, TASK_KEY_PREFIX

    assert RESEARCH_COLLECTION == "research_tasks"
    assert ARCHIVES == "research_report_archives"
    assert READY_KEY == "research:queue:ready"
    assert LEASES_KEY == "research:queue:leases"
    assert FAILED_KEY == "research:queue:failed"
    assert TASK_KEY_PREFIX == "research:queue:task:"


def test_env_example_contains_no_real_secret_values():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    secret_names = ("DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY")
    values = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip()
    for name in secret_names:
        assert values.get(name) == "", f"{name} must stay empty in .env.example"
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore
    assert "!.env.example" in gitignore
