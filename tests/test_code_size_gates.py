from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).parents[1] / "perf_benchmark"
COMPATIBILITY_CONFIG = set()
# The Trial contract deliberately keeps snapshots, commands, private adapters, and
# composition-time validation in one deep engine-owned module.
FILE_LINE_LIMITS = {
    # Strict Slot/Plugin config models replace the retired flat config families.
    "config/models.py": 720,
    "engine/load_engine.py": 1_160,
    "engine/trial.py": 539,
    # Route preparation is one bounded loading surface; these limits make the
    # larger concrete Loader/Profile contracts explicit without relaxing the
    # established package-wide limits.
    "datasets/preparation/__init__.py": 520,
    "datasets/preparation/loaders/__init__.py": 160,
    "datasets/preparation/loaders/support.py": 780,
    "datasets/preparation/loaders/catalog.py": 200,
    "datasets/preparation/profiles.py": 1200,
    # Chassis Online Observation + Observation Exposition (ADR-0088).
    "application/telemetry.py": 470,
    "application/observation_exposition.py": 160,
}

# Architecture Deepening v2 has an explicit, bounded budget for its new owned
# modules and migrated result adapters. Existing architecture ceilings remain fixed.
DEEPENING_FILES = {
    "application/plugin_execution.py",
    "application/ui_host.py",
    "engine/attempt_lifecycle.py",
    "results/evidence.py",
    "results/reporting/console.py",
    "results/reports.py",
    "results/run_projection.py",
}
# Preserve the established v2 ceiling; v3 runtime seams have their own budget.
DEEPENING_LINE_LIMIT = 780

# Trial Progress and Terminalization own runtime decisions, precedence, retry
# identity, cleanup, and terminal facts as one bounded internal seam.
TRIAL_RUNTIME_SEAM_FILES = {
    "engine/policy_binding.py",
    "engine/terminalization.py",
    "engine/trial_progress.py",
}
TRIAL_RUNTIME_SEAM_LINE_LIMIT = 210

# The lifecycle modules own preparation, concrete Load orchestration, and
# projection decisions behind async boundaries. Keep this deep surface separate
# without relaxing the established core/application ceiling.
LIFECYCLE_FILES = {
    "application/load_executor.py",
    "application/result_processor.py",
}
LIFECYCLE_LINE_LIMIT = 195

# Result Projection publication, copy-on-write migration, and projection-bound
# post-processing are the result-stage deep modules. Keep their surface explicit
# without spending the established reports/export budget.
RESULT_LIFECYCLE_FILES = {
    "results/projection_post_process.py",
    "results/result_projection.py",
}
RESULT_LIFECYCLE_LINE_LIMIT = 470

# Trial statistics owns the five-window projection as one bounded deep module.
STATISTICS_PROJECTION_FILES = {"results/projection.py", "results/trial_evidence.py"}
STATISTICS_PROJECTION_LINE_LIMIT = 380

# Candidate-wide token facts are one optional deep preparation module with a
# separate ceiling, so ordinary Dataset Loading cannot absorb its growth.
TOKEN_INDEX_FILES = {"datasets/preparation/token_index.py"}
TOKEN_INDEX_LINE_LIMIT = 140

# Dedicated persisted fact types and read-side decoding have their own bounded surface.
PERSISTED_FACT_FILES = {"results/facts.py", "results/report_facts.py"}
PERSISTED_FACT_LINE_LIMIT = 220
REPORTING_CONSOLE_FILES = {"results/reporting/console.py"}
REPORTING_CONSOLE_LINE_LIMIT = 180

# The local Web control plane owns HTTP/SSE presentation and worker supervision as a
# bounded adapter surface; it is not part of the measured execution core.
WEB_CONTROL_FILES = {"application/web_dashboard.py"}
WEB_CONTROL_LINE_LIMIT = 280

# TUI Host is a Run Host adapter (ADR-0089). Keep its chrome, wizard, and live
# strip off the measured execution-core budget, matching Web.
TUI_HOST_LINE_LIMIT = 2_700
UNOFFICIAL_LIVE_SERIES_FILES = {"application/unofficial_live_series.py"}

# Contract-path Direct CLI (ADR-0091) is a dedicated config overlay compiler.
DIRECT_CLI_FILES = {"config/direct_cli.py", "cli/direct_config.py"}
DIRECT_CLI_LINE_LIMIT = 420

# Durable Fact acceptance, online reduction, and provenance form one bounded result
# pipeline. They are not generic report/export helpers and must not consume that budget.
RESULT_FACT_PIPELINE_FILES = {
    "results/ingestion.py",
    "results/provenance.py",
    "results/reducer.py",
}
# Attempt cancellation facts and Logical Request retry linkage extend the durable
# request-result contract while remaining inside this dedicated pipeline.
RESULT_FACT_PIPELINE_LINE_LIMIT = 565

# Baseline comparison and evidence-backed findings are one read-only Analysis
# capability with a tighter budget than the generic result/report surface.
RESULT_ANALYSIS_FILES = {
    "results/baseline.py",
    "results/findings.py",
}
RESULT_ANALYSIS_LINE_LIMIT = 260
# Ticket 03 adds the private bounded Trial evidence implementation beside the
# existing projection; its dedicated statistics budget must not relax the
# established Results package ceiling.
RESULT_PACKAGE_LINE_LIMIT = 4_000

# Telemetry and profiler adapters are explicit diagnostics, kept outside the measured
# execution core and bounded independently from ordinary application orchestration.
OBSERVABILITY_ADAPTER_FILES = {
    "application/profiler.py",
    "application/telemetry.py",
    "application/observation_exposition.py",
}
OBSERVABILITY_ADAPTER_LINE_LIMIT = 800
# Request-level cancellation adds bounded Attempt lifecycle and retry orchestration.
# The unified plugin/cancellation runtime adds a bounded cross-layer contract
# while keeping the retired scheduler lanes removed.
# Trial progress and terminalization are explicit internal core seams.
# Observation Exposition wiring in Load Execution adds a small Chassis surface.
CORE_PACKAGE_LINE_LIMIT = 9_120

# The native loading chain owns SDK streaming, bounded preparation, media localization,
# source generation, feed prefetch, and supply calibration. Keep that explicit expansion
# separate so the pre-existing Dataset blueprint budget cannot be consumed silently.
DATASET_LOADING_FILES = {
    "application/dataset_preparation.py",
    "application/canonical_protocol.py",
    "application/canonical_workload.py",
    "application/dataset_lifecycle.py",
    "application/selection_assembly.py",
    "application/tokenization.py",
    "application/workload_preparer.py",
    "application/process_metrics.py",
    "application/supply_calibration.py",
    "application/trial_allocation.py",
    "application/workload_feed.py",
    "datasets/path_index.py",
    "datasets/preparation/__init__.py",
    "datasets/preparation/cache.py",
    "datasets/preparation/canonical_arrow.py",
    "datasets/preparation/configuration.py",
    "datasets/preparation/construction.py",
    "datasets/preparation/empirical.py",
    "datasets/preparation/generation.py",
    "datasets/preparation/loaders/__init__.py",
    "datasets/preparation/loaders/support.py",
    "datasets/preparation/loaders/catalog.py",
    "datasets/preparation/loaders/contract.py",
    "datasets/preparation/parquet_store.py",
    "datasets/preparation/preparer.py",
    "datasets/preparation/profile_contract.py",
    "datasets/preparation/profiles.py",
    "datasets/preparation/routes.py",
    "datasets/preparation/media.py",
    "datasets/preparation/prepared_workload.py",
    "datasets/preparation/serde.py",
}
# The route refactor adds typed Loader/Profile resolution, the Arrow host contract,
# canonical storage, and four fixed preparation routes. Profile lifecycle hardening adds
# strict discovery, lifecycle boundaries, the frozen Route handoff, isolated Global Seed
# streams, and memory-derived batch, file-window, concurrency, and format resolution.
DATASET_LOADING_LINE_LIMIT = 6_800

# Plugin schemas, factories, descriptors, Catalog, Typed Host Contracts, and
# package rosters form one bounded extension surface. Catalog/contracts live
# under plugins/ (not the package root), so this cap includes that Chassis
# hosting seam together with every Plugin identity package.
# Thickened Plugin packages own render/decode/normalize/resolve logic in-tree.
PLUGIN_SURFACE_LINE_LIMIT = 4_600  # one package per identity; family abstract bases + helpers


def _python_files(path: Path):
    return tuple(
        file for file in path.rglob("*.py") if "repository/tokenizer" not in file.as_posix()
    )


def _lines(path: Path) -> int:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return len(ast.unparse(tree).splitlines())


def _is_deepening(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in DEEPENING_FILES


def _is_trial_runtime_seam(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in TRIAL_RUNTIME_SEAM_FILES


def _is_dataset_loading(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in DATASET_LOADING_FILES


def _is_lifecycle(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in LIFECYCLE_FILES


def _is_result_lifecycle(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in RESULT_LIFECYCLE_FILES


def _is_statistics_projection(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in STATISTICS_PROJECTION_FILES


def _is_token_index(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in TOKEN_INDEX_FILES


def _is_plugin_surface(path: Path) -> bool:
    return path.is_relative_to(ROOT / "plugins")


def _is_tui_host(path: Path) -> bool:
    return path.is_relative_to(ROOT / "tui") or str(path.relative_to(ROOT)) in UNOFFICIAL_LIVE_SERIES_FILES


def _is_direct_cli(path: Path) -> bool:
    return str(path.relative_to(ROOT)) in DIRECT_CLI_FILES


def test_production_code_size_gates() -> None:
    files = _python_files(ROOT)
    command_adapters = _python_files(ROOT / "cli" / "commands")
    deepening = tuple(path for path in files if _is_deepening(path))
    trial_runtime_seam = tuple(path for path in files if _is_trial_runtime_seam(path))
    dataset_loading = tuple(path for path in files if _is_dataset_loading(path))
    lifecycle = tuple(path for path in files if _is_lifecycle(path))
    result_lifecycle = tuple(path for path in files if _is_result_lifecycle(path))
    statistics_projection = tuple(path for path in files if _is_statistics_projection(path))
    token_index = tuple(path for path in files if _is_token_index(path))
    plugin_surface = tuple(path for path in files if _is_plugin_surface(path))
    persisted_facts = tuple(
        path for path in files if str(path.relative_to(ROOT)) in PERSISTED_FACT_FILES
    )
    reporting_console = tuple(
        path for path in files if str(path.relative_to(ROOT)) in REPORTING_CONSOLE_FILES
    )
    web_control = tuple(path for path in files if str(path.relative_to(ROOT)) in WEB_CONTROL_FILES)
    tui_host = tuple(path for path in files if _is_tui_host(path))
    direct_cli = tuple(path for path in files if _is_direct_cli(path))
    result_fact_pipeline = tuple(
        path for path in files if str(path.relative_to(ROOT)) in RESULT_FACT_PIPELINE_FILES
    )
    result_analysis = tuple(
        path for path in files if str(path.relative_to(ROOT)) in RESULT_ANALYSIS_FILES
    )
    observability_adapters = tuple(
        path for path in files if str(path.relative_to(ROOT)) in OBSERVABILITY_ADAPTER_FILES
    )
    deepening = tuple(path for path in deepening if path not in reporting_console)
    established = tuple(
        path
        for path in files
        if path not in deepening
        and path not in trial_runtime_seam
        and path not in dataset_loading
        and path not in lifecycle
        and path not in result_lifecycle
        and path not in statistics_projection
        and path not in token_index
        and path not in plugin_surface
        and path not in persisted_facts
        and path not in reporting_console
        and path not in web_control
        and path not in tui_host
        and path not in direct_cli
        and path not in result_fact_pipeline
        and path not in result_analysis
        and path not in observability_adapters
    )
    oversized = {
        str(path.relative_to(ROOT)): _lines(path)
        for path in files
        if path not in tui_host
        and _lines(path) > FILE_LINE_LIMITS.get(str(path.relative_to(ROOT)), 460)
    }
    core_surface = (
        *_python_files(ROOT / "core"),
        *_python_files(ROOT / "engine"),
        *_python_files(ROOT / "application"),
    )
    established_core = tuple(
        path
        for path in core_surface
        if path not in deepening
        and path not in trial_runtime_seam
        and path not in dataset_loading
        and path not in lifecycle
        and path not in web_control
        and path not in tui_host
        and path not in observability_adapters
    )

    # The contract phase has one Trial loop; retired scheduler lanes must not grow back.
    # CLI command adapters grow when a real user-facing operation is added, so they have
    # a separate tight budget and cannot consume the core architecture's remaining space.
    assert sum(map(_lines, established)) <= 12_950
    assert (
        sum(map(_lines, established))
        - sum(_lines(path) for path in established if path in command_adapters)
        <= 11_950
    )
    assert sum(map(_lines, deepening)) <= DEEPENING_LINE_LIMIT
    assert sum(map(_lines, trial_runtime_seam)) <= TRIAL_RUNTIME_SEAM_LINE_LIMIT
    assert sum(map(_lines, dataset_loading)) <= DATASET_LOADING_LINE_LIMIT
    assert sum(map(_lines, lifecycle)) <= LIFECYCLE_LINE_LIMIT
    assert sum(map(_lines, result_lifecycle)) <= RESULT_LIFECYCLE_LINE_LIMIT
    assert sum(map(_lines, statistics_projection)) <= STATISTICS_PROJECTION_LINE_LIMIT
    assert sum(map(_lines, token_index)) <= TOKEN_INDEX_LINE_LIMIT
    assert sum(map(_lines, plugin_surface)) <= PLUGIN_SURFACE_LINE_LIMIT
    assert sum(map(_lines, persisted_facts)) <= PERSISTED_FACT_LINE_LIMIT
    assert sum(map(_lines, reporting_console)) <= REPORTING_CONSOLE_LINE_LIMIT
    assert sum(map(_lines, web_control)) <= WEB_CONTROL_LINE_LIMIT
    assert sum(map(_lines, tui_host)) <= TUI_HOST_LINE_LIMIT
    assert sum(map(_lines, direct_cli)) <= DIRECT_CLI_LINE_LIMIT
    assert sum(map(_lines, result_fact_pipeline)) <= RESULT_FACT_PIPELINE_LINE_LIMIT
    assert sum(map(_lines, result_analysis)) <= RESULT_ANALYSIS_LINE_LIMIT
    assert sum(map(_lines, observability_adapters)) <= OBSERVABILITY_ADAPTER_LINE_LIMIT
    assert sum(map(_lines, command_adapters)) <= 1_005
    assert oversized == {}
    # Plugin activation, request cancellation, and runtime credential binding add
    # bounded Chassis-owned state without reopening retired architecture lanes.
    assert (
        sum(map(_lines, established_core))
        # Global-seed scheduling owns its deterministic runtime bindings and
        # isolated random-stream derivation at this boundary.
        <= 6_050
    )
    assert (
        sum(
            _lines(path)
            for path in core_surface
            if path not in trial_runtime_seam and path not in tui_host
        )
        <= CORE_PACKAGE_LINE_LIMIT
    )


def test_blueprint_package_size_gates() -> None:
    config_main = tuple(
        path
        for path in _python_files(ROOT / "config")
        if path.name not in COMPATIBILITY_CONFIG and not _is_direct_cli(path)
    )

    cli_main = tuple(
        path
        for path in _python_files(ROOT / "cli")
        if "commands" not in path.parts and not _is_direct_cli(path)
    )

    dataset_files = _python_files(ROOT / "datasets")
    assert sum(_lines(path) for path in dataset_files if not _is_dataset_loading(path)) <= 2_900
    # Canonical media assembly and API-key selection share one bounded protocol surface.
    assert sum(map(_lines, _python_files(ROOT / "protocols"))) <= 1_140
    result_files = _python_files(ROOT / "results")
    generic_results = tuple(
        path
        for path in result_files
        if not _is_deepening(path)
        and not _is_result_lifecycle(path)
        and not _is_statistics_projection(path)
        and str(path.relative_to(ROOT)) not in PERSISTED_FACT_FILES
        and str(path.relative_to(ROOT)) not in REPORTING_CONSOLE_FILES
        and str(path.relative_to(ROOT)) not in RESULT_FACT_PIPELINE_FILES
        and str(path.relative_to(ROOT)) not in RESULT_ANALYSIS_FILES
    )
    # fact_acceptance moved from the package root into results/; keep the
    # generic results ceiling explicit for that Chassis fact-boundary helper.
    assert sum(map(_lines, generic_results)) <= 1_650
    assert (
        sum(
            _lines(path)
            for path in result_files
            if str(path.relative_to(ROOT)) != "results/trial_evidence.py"
        )
        <= RESULT_PACKAGE_LINE_LIMIT
    )
    # ADR-0005 adds curated options, schema help, typed errors, and secret redaction.
    # Dataset route settings and the stats command share the strict config/CLI
    # surface; Benchmark Definition compilation also lives under config/.
    # Contract-path Direct CLI (ADR-0091) has its own compiler module budget.
    assert sum(map(_lines, (*config_main, *cli_main))) <= 1_310
    assert sum(map(_lines, tuple(path for path in _python_files(ROOT) if _is_direct_cli(path)))) <= DIRECT_CLI_LINE_LIMIT
