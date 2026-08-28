from __future__ import annotations

import ast
import importlib.util
import inspect
import sys
from pathlib import Path

import pytest

from perf_benchmark.core.models import MetricName
from perf_benchmark.application import phase_execution, scheduling
from perf_benchmark.application.workload_feed import WorkloadFeed
from perf_benchmark.results.models import (
    DEFAULT_REPORT_FILENAME,
    REPORT_POST_PROCESS_KIND,
)
from perf_benchmark.results.reports import ReportQueryService, ReportService


PACKAGE_ROOT = Path(__file__).parents[1] / "perf_benchmark"
PRESENTATION_MODULES = {
    "cli",
    "dataset_stats",
    "entrypoint",
    "orchestration",
    "sync_cli",
}


@pytest.mark.parametrize(
    ("layer", "forbidden"),
    [
        (
            "core",
            {"application", "config", "datasets", "engine", "protocols", "results"},
        ),
        ("datasets", {"application", "config", "engine", "protocols", "results"}),
        ("protocols", {"application", "config", "datasets", "engine", "results"}),
        ("engine", {"application", "config", "datasets", "results"}),
        ("results", {"application", "config", "datasets", "engine", "protocols"}),
    ],
)
def test_layers_do_not_import_forbidden_siblings(layer: str, forbidden: set[str]) -> None:
    violations = []
    for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            parts = node.module.split(".")
            if parts[:1] == ["perf_benchmark"] and len(parts) > 1:
                imported_layer = parts[1]
                if imported_layer in forbidden:
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {node.module}")

    assert violations == []


def test_dataset_profiles_do_not_import_legacy_normalizers_or_raw_records() -> None:
    root = PACKAGE_ROOT / "datasets" / "preparation"
    forbidden = (
        "perf_benchmark.datasets.adapters",
        "perf_benchmark.datasets.io",
        "perf_benchmark.datasets.recipes.normalizer",
    )
    violations = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            module = node.module if isinstance(node, ast.ImportFrom) else None
            if module and module.startswith(forbidden):
                violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []


def test_dataset_profiles_do_not_import_loader_or_source_io_implementations() -> None:
    path = PACKAGE_ROOT / "datasets" / "preparation" / "profiles.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    forbidden = {
        "perf_benchmark.datasets.preparation.loaders",
        "duckdb",
        "openpyxl",
        "pyarrow.dataset",
        "pyarrow.parquet",
    }
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
        elif isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)

    assert imports.isdisjoint(forbidden)


def test_core_imports_only_stdlib_and_core_modules() -> None:
    violations = []
    for path in sorted((PACKAGE_ROOT / "core").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                root = module.split(".", 1)[0]
                if root not in sys.stdlib_module_names and not module.startswith(
                    "perf_benchmark.core"
                ):
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")

    assert violations == []


def test_core_does_not_perform_filesystem_io() -> None:
    forbidden = {"open", "read_bytes", "read_text", "write_bytes", "write_text"}
    violations = []
    for path in sorted((PACKAGE_ROOT / "core").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        violations.extend(
            f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}:{node.func.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in forbidden
        )
    assert violations == []


def test_domain_packages_do_not_import_presentation_modules() -> None:
    violations = []
    for layer in ("application", "core", "datasets", "engine", "protocols", "results"):
        for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    parts = node.module.split(".")
                    if parts[:1] == ["perf_benchmark"] and parts[-1] in PRESENTATION_MODULES:
                        violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {node.module}")
    assert violations == []


def test_results_package_does_not_import_cli() -> None:
    violations = []
    for path in sorted((PACKAGE_ROOT / "results").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            modules = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else []
            )
            for module in modules:
                if module == "perf_benchmark.cli" or module.startswith("perf_benchmark.cli."):
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")

    assert violations == []


@pytest.mark.parametrize("layer", ["core", "engine"])
def test_runtime_layers_do_not_own_io_adapters(layer: str) -> None:
    forbidden = {"aiohttp", "sqlite3", "pandas", "tqdm"}
    violations = []
    for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module]
            else:
                continue
            for module in modules:
                if module.split(".", 1)[0] in forbidden:
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")

    assert violations == []


def test_runtime_control_flow_does_not_use_string_policy_values() -> None:
    violations = []
    for layer in ("core", "engine", "application"):
        for path in sorted((PACKAGE_ROOT / layer).rglob("*.py")):
            if path in {
                PACKAGE_ROOT / "core/diagnostics.py",
                PACKAGE_ROOT / "core/runtime_protocol.py",
                PACKAGE_ROOT / "core/runtime_loopback.py",
                PACKAGE_ROOT / "engine/cancellation.py",
                PACKAGE_ROOT / "application/assembly.py",
                PACKAGE_ROOT / "application/components.py",
                PACKAGE_ROOT / "application/dataset_assembly.py",
                PACKAGE_ROOT / "application/dataset_preparation.py",
                PACKAGE_ROOT / "application/load_executor.py",
                PACKAGE_ROOT / "application/observation_bindings.py",
                PACKAGE_ROOT / "application/phase_execution.py",
                PACKAGE_ROOT / "application/result_processor.py",
                PACKAGE_ROOT / "application/scheduling.py",
                PACKAGE_ROOT / "application/trial_assembly.py",
                PACKAGE_ROOT / "application/process_metrics.py",
                PACKAGE_ROOT / "application/supply_calibration.py",
                PACKAGE_ROOT / "application/trial_allocation.py",
                PACKAGE_ROOT / "application/workload_feed.py",
                PACKAGE_ROOT / "application/web_dashboard.py",
                PACKAGE_ROOT / "application/telemetry.py",
            }:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Compare):
                    operands = (node.left, *node.comparators)
                    string_policy = any(
                        isinstance(item, ast.Constant)
                        and isinstance(item.value, str)
                        or isinstance(item, (ast.List, ast.Set, ast.Tuple))
                        and any(
                            isinstance(value, ast.Constant) and isinstance(value.value, str)
                            for value in item.elts
                        )
                        for item in operands
                    )
                elif isinstance(node, ast.IfExp):
                    string_policy = any(
                        isinstance(item, ast.Constant) and isinstance(item.value, str)
                        for item in (node.body, node.orelse)
                    )
                elif isinstance(node, ast.MatchValue):
                    string_policy = isinstance(node.value, ast.Constant) and isinstance(
                        node.value.value, str
                    )
                else:
                    string_policy = (
                        isinstance(node, ast.Return)
                        and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)
                    )
                if string_policy:
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")

    assert violations == []


def test_load_engine_has_one_trial_execution_interface() -> None:
    load_engine_path = PACKAGE_ROOT / "engine/load_engine.py"
    tree = ast.parse(load_engine_path.read_text(encoding="utf-8"), filename=str(load_engine_path))
    load_engine = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "LoadEngine"
    )
    public_async_methods = {
        node.name
        for node in load_engine.body
        if isinstance(node, ast.AsyncFunctionDef) and not node.name.startswith("_")
    }

    assert public_async_methods == {"run_trial"}
    assert not (PACKAGE_ROOT / "engine/fixed_concurrency.py").exists()
    assert not (PACKAGE_ROOT / "engine/session_rate.py").exists()


def test_engine_has_no_controller_owned_async_loop() -> None:
    indefinite_async_loops = []
    for path in sorted((PACKAGE_ROOT / "engine").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for class_node in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for method in (
                node for node in class_node.body if isinstance(node, ast.AsyncFunctionDef)
            ):
                if any(
                    isinstance(node, ast.While)
                    and isinstance(node.test, ast.Constant)
                    and node.test.value is True
                    for node in ast.walk(method)
                ):
                    indefinite_async_loops.append((path.name, class_node.name, method.name))

    assert indefinite_async_loops == [
        ("load_engine.py", "_EventLoopLagProbe", "run"),
        ("load_engine.py", "LoadEngine", "run_trial"),
    ]


def test_canonical_scheduling_has_no_retired_imports_or_expansion_aliases() -> None:
    retired = {
        "perf_benchmark.engine.fixed_concurrency",
        "perf_benchmark.engine.session_rate",
    }
    violations = []
    for layer in ("application", "engine"):
        for path in sorted((PACKAGE_ROOT / layer).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if node.module in retired or node.module.startswith("perf_benchmark.compat"):
                        violations.append(
                            f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}:{node.module}"
                        )
                    violations.extend(
                        f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}:{alias.asname}"
                        for alias in node.names
                        if alias.asname and alias.asname.startswith("Legacy")
                    )

    assert violations == []


def test_plugin_boundary_has_no_duplicate_api_key_or_external_runtime_adapter() -> None:
    repository_root = PACKAGE_ROOT.parent
    assert not (PACKAGE_ROOT / "api_keys.py").exists()
    assert not (repository_root / "runtime" / "goadapter").exists()


def test_architecture_deepening_has_no_retired_facades_or_tuple_preparation_seam() -> None:
    violations = []
    compatibility_root = PACKAGE_ROOT / "compat"
    retired_facades = {
        "cli_direct_config.py",
        "cli_runtime.py",
        "console_report.py",
        "dataset_stats.py",
        "entrypoint.py",
        "html_report.py",
        "orchestration.py",
        "sync_cli.py",
        "tokenizer_repository.py",
    }
    assert not retired_facades.intersection(path.name for path in compatibility_root.glob("*.py"))
    repository_root = PACKAGE_ROOT.parent
    paths = (*PACKAGE_ROOT.rglob("*.py"), *(repository_root / "tests").rglob("*.py"))
    for path in sorted(paths):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "perf_benchmark.application.dataset_lifecycle":
                    if any(alias.name == "_prepare_dataset" for alias in node.names):
                        violations.append(f"{path.relative_to(repository_root)}:{node.lineno}")
            if isinstance(node, ast.FunctionDef) and node.name == "_prepare_dataset":
                violations.append(f"{path.relative_to(repository_root)}:{node.lineno}")
    assert violations == []


def test_architecture_constraints_match_adr_and_domain_glossary() -> None:
    context_path = PACKAGE_ROOT.parent / ".agents/domain/CONTEXT.md"
    spec_path = PACKAGE_ROOT.parent / ".scratch/architecture-deepening/spec.md"
    adr_path = (
        PACKAGE_ROOT.parent / ".agents/domain/adr/0002-unify-trial-scheduling-in-load-engine.md"
    )
    if not (context_path.is_file() and spec_path.is_file() and adr_path.is_file()):
        pytest.skip("internal .agents/.scratch docs are not in the published tree")
    context = context_path.read_text(encoding="utf-8")
    assert "**Runtime Artifact Cache**" in context
    assert "Trial Runtime" not in context
    spec = spec_path.read_text(encoding="utf-8")
    for term in ("Prepared Dataset", "Runtime Artifact", "Run Provenance"):
        assert term in spec
    adr = adr_path.read_text(encoding="utf-8")
    assert "duplicated scheduling paths are forbidden" in adr


def test_runtime_artifact_tests_use_public_seams() -> None:
    resource_modules = {
        "dataset_resource_module",
        "tokenizer_resource_module",
        "artifact_resource_module",
    }
    violations = []
    for path in sorted((PACKAGE_ROOT.parent / "tests").rglob("*.py")):
        if path == Path(__file__):
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        violations.extend(
            f"{path.relative_to(PACKAGE_ROOT.parent)}:{node.lineno}:{node.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id in resource_modules
            and node.attr.startswith("_")
        )
        if ".resource-manifest.json" in source or "manifest_path" in source:
            violations.append(f"{path.relative_to(PACKAGE_ROOT.parent)}:cache-layout")
    assert violations == []


def test_metric_names_have_one_runtime_definition() -> None:
    allowed = {
        PACKAGE_ROOT / "core/models.py",
        PACKAGE_ROOT / "results/metric_catalog.py",
        PACKAGE_ROOT / "results/models.py",
        PACKAGE_ROOT / "results/projection.py",
        PACKAGE_ROOT / "results/repetitions.py",
        PACKAGE_ROOT / "results/trial_criteria.py",
    }
    values = {item.value for item in MetricName}
    violations = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if path in allowed:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        violations.extend(
            f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}:{node.value}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and (
                node.value in values
                or any(f"'{value}'" in node.value or f'"{value}"' in node.value for value in values)
            )
        )

    assert violations == []


def test_report_protocol_strings_have_one_runtime_definition() -> None:
    definition = PACKAGE_ROOT / "results/models.py"
    values = {
        DEFAULT_REPORT_FILENAME,
        REPORT_POST_PROCESS_KIND,
    }
    violations = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        if path == definition:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        violations.extend(
            f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}:{node.value}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and node.value in values
        )

    assert violations == []


def test_report_query_service_does_not_own_renderer_implementations() -> None:
    path = PACKAGE_ROOT / "results/reports.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    query = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "ReportQueryService"
    )
    query_methods = {node.name for node in query.body if isinstance(node, ast.FunctionDef)}
    renderers = {
        node.name
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("render_")
    }

    assert ReportService is ReportQueryService
    assert not query_methods & renderers
    assert "render_xlsx" not in renderers
    assert "render_comparison_xlsx" not in renderers
    assert "render_csv" not in renderers
    assert "render_comparison_csv" not in renderers
    assert "render_html" not in renderers
    assert "render_comparison_html" not in renderers
    assert "render_requests_csv" not in renderers


def test_results_use_focused_persistence_capabilities_without_wide_store() -> None:
    store_path = PACKAGE_ROOT / "results/store.py"
    violations = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "perf_benchmark.results.store":
                violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")
            if isinstance(node, ast.Name) and node.id == "SqliteResultStore":
                violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")

    assert not store_path.exists()
    assert violations == []


def test_sync_cli_uses_focused_run_projection_without_sql_or_fact_ingestion() -> None:
    imports = []
    for path in sorted((PACKAGE_ROOT / "cli").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imports.extend(
            node.module
            for node in tree.body
            if isinstance(node, ast.ImportFrom) and node.module is not None
        )

    assert "perf_benchmark.results.result_projection" in imports
    assert "perf_benchmark.results.ingestion" not in imports


def test_deep_module_architecture_exposes_only_canonical_seams() -> None:
    retired_modules = (
        "perf_benchmark.application.sweep",
        "perf_benchmark.application.warmup",
        "perf_benchmark.datasets.pipeline",
        "perf_benchmark.datasets.plugins",
        "perf_benchmark.datasets.adapters",
        "perf_benchmark.datasets.io",
        "perf_benchmark.results.session_warmup",
        "perf_benchmark.results.store",
    )
    private_test_seams = []
    for path in sorted(PACKAGE_ROOT.parent.joinpath("tests").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        runtime_state_factories = {
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "perf_benchmark.engine.runtime_state"
            for alias in node.names
        }
        runtime_state_instances = {
            target.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id in runtime_state_factories
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        private_test_seams.extend(
            f"{path.name}:{node.lineno}:{node.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and node.attr.startswith("_")
            and isinstance(node.value, ast.Name)
            and node.value.id in runtime_state_instances
        )

    assert all(importlib.util.find_spec(module) is None for module in retired_modules)
    assert not hasattr(scheduling, "PolicyParts")
    assert not hasattr(phase_execution, "FirstTurnPreparation")
    assert private_test_seams == []
    context_path = PACKAGE_ROOT.parent / ".agents/domain/CONTEXT.md"
    if context_path.is_file():
        assert "Trial Runtime" not in context_path.read_text(encoding="utf-8")
    assert inspect.iscoroutinefunction(phase_execution.TrialPhaseExecutor.execute)
    assert inspect.iscoroutinefunction(WorkloadFeed.fetch_units_async)
    assert inspect.iscoroutinefunction(WorkloadFeed.fetch_turn_async)
    assert not hasattr(WorkloadFeed, "fetch_units")
    assert not hasattr(WorkloadFeed, "fetch_turn")
    assert inspect.iscoroutinefunction(WorkloadFeed.close)
    assert isinstance(WorkloadFeed.diagnostics, property)


def test_public_run_contract_contains_no_retired_config_or_plugin_seams() -> None:
    forbidden_identifiers = {
        "OutputConfig",
        "SamplingConfigModel",
        "SweepConfig",
        "WarmupConfig",
        "FirstTurnStateStore",
        "warmup_first_turn",
        "first_turn_state",
        '"event-subscriber"',
    }
    violations = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for identifier in forbidden_identifiers:
            if identifier in text:
                violations.append(f"{path.relative_to(PACKAGE_ROOT)}:{identifier}")

    assert violations == []


def test_package_root_contains_only_package_entrypoints() -> None:
    allowed = {"__init__.py", "__main__.py"}
    root_modules = {path.name for path in PACKAGE_ROOT.glob("*.py")}
    assert root_modules == allowed


def test_retired_root_plugin_module_paths_are_gone() -> None:
    retired = {
        "plugin_catalog.py",
        "plugin_contracts.py",
        "benchmark_definition.py",
        "transport.py",
        "cancellation.py",
        "retry.py",
        "distributions.py",
        "randomness.py",
        "fact_acceptance.py",
        "api_keys.py",
    }
    assert not retired.intersection(path.name for path in PACKAGE_ROOT.glob("*.py"))
    assert not (PACKAGE_ROOT / "plugins" / "protocol" / "openai_vectors").exists()


_PLUGIN_CAPABILITIES = ("dataset", "workload", "protocol", "selection", "delivery")
_PLUGIN_COMMON_NAMES = {"common", "session"}


def test_plugin_packages_do_not_import_other_plugin_identities() -> None:
    violations = []
    plugins_root = PACKAGE_ROOT / "plugins"
    for capability in _PLUGIN_CAPABILITIES:
        capability_root = plugins_root / capability
        if not capability_root.is_dir():
            continue
        identities = {
            path.name
            for path in capability_root.iterdir()
            if path.is_dir() and path.name not in _PLUGIN_COMMON_NAMES and not path.name.startswith("_")
        }
        for identity in identities:
            identity_root = capability_root / identity
            for path in sorted(identity_root.rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.ImportFrom) or not node.module:
                        continue
                    parts = node.module.split(".")
                    if (
                        len(parts) >= 4
                        and parts[0] == "perf_benchmark"
                        and parts[1] == "plugins"
                        and parts[2] == capability
                        and parts[3] in identities
                        and parts[3] != identity
                    ):
                        violations.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports {node.module}"
                        )
    assert violations == []


def test_no_imports_of_retired_plugin_module_paths() -> None:
    forbidden_prefixes = (
        "perf_benchmark.plugin_catalog",
        "perf_benchmark.plugin_contracts",
        "perf_benchmark.benchmark_definition",
        "perf_benchmark.transport",
        "perf_benchmark.cancellation",
        "perf_benchmark.retry",
        "perf_benchmark.distributions",
        "perf_benchmark.randomness",
        "perf_benchmark.fact_acceptance",
        "perf_benchmark.plugins.protocol.openai_vectors",
    )
    violations = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            module = node.module if isinstance(node, ast.ImportFrom) else None
            if module and module.startswith(forbidden_prefixes):
                violations.append(f"{path.relative_to(PACKAGE_ROOT)} imports {module}")
    assert violations == []
