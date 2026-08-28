from __future__ import annotations

import ast
import sys
from pathlib import Path


PACKAGE_ROOT = Path(__file__).parents[1] / "perf_benchmark"


def _imports(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return tuple(modules)


def test_domain_layers_follow_the_dependency_direction() -> None:
    forbidden = {
        "core": {"application", "config", "datasets", "engine", "plugins", "protocols", "results"},
        "datasets": {"application", "config", "engine", "protocols", "results"},
        "protocols": {"application", "config", "datasets", "engine", "results"},
        "engine": {"application", "config", "datasets", "results"},
        "results": {"application", "config", "datasets", "engine", "protocols"},
    }
    violations = []
    for layer, blocked in forbidden.items():
        for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
            for module in _imports(path):
                parts = module.split(".")
                if parts[:1] == ["perf_benchmark"] and len(parts) > 1 and parts[1] in blocked:
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_core_uses_only_stdlib_and_core_modules() -> None:
    violations = []
    for path in sorted((PACKAGE_ROOT / "core").rglob("*.py")):
        for module in _imports(path):
            if module.split(".", 1)[0] not in sys.stdlib_module_names and not module.startswith(
                "perf_benchmark.core"
            ):
                violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_engine_exposes_one_trial_entrypoint_without_concrete_plugins() -> None:
    path = PACKAGE_ROOT / "engine/kernel/load_engine.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    load_engine = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "LoadEngine"
    )
    public_async = {
        node.name
        for node in load_engine.body
        if isinstance(node, ast.AsyncFunctionDef) and not node.name.startswith("_")
    }
    concrete_plugin_imports = [
        module
        for engine_path in (PACKAGE_ROOT / "engine").rglob("*.py")
        for module in _imports(engine_path)
        if module.startswith("perf_benchmark.plugins.")
        and not module.startswith("perf_benchmark.plugins.host")
    ]
    assert public_async == {"run_trial"}
    assert concrete_plugin_imports == []


def test_retired_modules_and_compatibility_shims_are_absent() -> None:
    retired = {
        "application/components.py",
        "application/scheduling.py",
        "engine/load_engine.py",
        "engine/trial.py",
        "engine/workload_resolution.py",
        "plugins/catalog.py",
        "plugins/contracts.py",
        "scheduling/models.py",
        "scheduling/randomness.py",
        "scheduling/ready_selection.py",
        "datasets/preparation/independent_profiles.py",
        "results/mysql.py",
        "results/reporting/console.py",
    }
    assert not {name for name in retired if (PACKAGE_ROOT / name).exists()}
    for family in ("dataset", "delivery", "loader", "observation", "protocol", "selection", "workload"):
        assert not (PACKAGE_ROOT / "plugins" / family / "base.py").exists()


def test_plugin_packages_do_not_import_peer_identities() -> None:
    plugins_root = PACKAGE_ROOT / "plugins"
    violations = []
    for family_root in sorted(path for path in plugins_root.iterdir() if path.is_dir()):
        identities = {
            path.name
            for path in family_root.iterdir()
            if path.is_dir() and not path.name.startswith("_") and path.name not in {"common", "session"}
        }
        for identity in identities:
            for path in (family_root / identity).rglob("*.py"):
                prefix = f"perf_benchmark.plugins.{family_root.name}."
                for module in _imports(path):
                    if module.startswith(prefix):
                        imported = module.removeprefix(prefix).split(".", 1)[0]
                        if imported in identities and imported != identity:
                            violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_domain_packages_do_not_import_presentation_layers() -> None:
    violations = []
    for layer in ("application", "core", "datasets", "engine", "protocols", "results"):
        for path in (PACKAGE_ROOT / layer).rglob("*.py"):
            for module in _imports(path):
                if module == "perf_benchmark.cli" or module.startswith(
                    ("perf_benchmark.cli.", "perf_benchmark.tui.")
                ):
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []
