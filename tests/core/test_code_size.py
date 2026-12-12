"""Responsibility-based physical line report; unknown source remains core."""

from collections import Counter
from io import BytesIO
from pathlib import Path
import subprocess
import tarfile
from types import SimpleNamespace

import pytest

from perf_benchmark.plugins import create_registry


SOFT_LIMIT = 11000
# Exact files keep new modules/directories core until their responsibility is reviewed.
NON_CORE = {
    "application": (
        "CLI parsing, configuration loading, entrypoints, read-only result views and package version",
        ("__init__.py", "__main__.py", "app/__init__.py", "app/main.py", "app/config.py", "app/report.py",
         "app/results/__init__.py", "app/results/http.py", "app/results/service.py",
         "app/results/queries.py", "app/results/projections.py", "app/results/statistics.py",
         "app/results/web.py",  # Static UI assets/navigation; no measurement or result lifecycle.
         # Read-only peak/compliance rows for console and HTML. No search, formula, or Run lifecycle.
         "app/sweep_capacity.py",
         # Read-only Pareto projection for the HTML report. No formula or Run lifecycle.
         "app/pareto.py",
         "app/control.py", "app/control_config.py",  # Read-only allowlisted YAML launch preview; no execution lifecycle.
         "app/task_records.py", "app/task_retention.py",  # Web admission metadata and directory maintenance use Saver leases.
         "app/redaction.py",  # Credential detection for application previews/evidence; no measurement facts.
         "app/tui.py", "app/live_tui.py", "app/experiments.py",
         "app/fast_run.py", "app/fast_rust/src/lib.rs", "app/fast_rust/src/rng.rs", "app/fast_rust/src/writer.rs"),
    ),
    "integration": (
        "Prometheus/OTLP conversion, standalone observation consumer and diagnostic queries",
        ("app/observe.py", "integrations/__init__.py", "integrations/observation_export.py",
         "integrations/diagnostic_queries.py",  # Concrete bounded Prometheus projections; no Run lifecycle.
         "integrations/run_diagnostics.py",  # Observer-only inference Prometheus projections.
         "integrations/response_quality_judge.py",  # Concrete HTTP judge protocol; no queue/Run/result lifecycle.
         "app/results/observation.py",
         "app/results/monitor.py",  # Fixed Prometheus diagnostic previews; no execution or formal metrics.
         "app/evidence.py", "app/preparation.py",
         # vLLM /metrics window scrape. Calls the corpus counter window; no formula or Run status.
         "integrations/prefix_cache_observation.py"),
    ),
    "hook": (
        "Concrete Hooks, plus background-call deadline parsing and the bounded await",
        ("hooks/__init__.py", "hooks/request_parameters.py", "hooks/lifecycle.py",
         "hooks/deadline.py"),  # timeout_seconds and one fact-hook await. No metrics, queue, or Run status.
    ),
    "corpus": (
        "Independent offline dataset tools, outside the Run execution lifecycle",
        ("corpus/__init__.py", "corpus/cache.py", "corpus/common.py", "corpus/compare.py", "corpus/generation.py",
         "corpus/inspect.py",
         "corpus/prefix_cache.py",  # Pure vLLM prefix-cache counter window. No scrape and no result lifecycle.
         "corpus/profile.py", "corpus/requests.py", "corpus/service.py", "corpus/source.py", "corpus/synthetic.py",
         "corpus/text_workloads.py",  # Offline embedding/rerank inputs; no Run lifecycle or formal metrics.
         "corpus/trace_prepare.py", "corpus/trace_sources.py", "corpus/trace_servegen.py",
         "corpus/agentx_chains.py",  # Offline source context-chain reconstruction; no execution lifecycle.
         # Offline AgentX 1.0.7 recorded-context token geometry. Called only by corpus.trace_prepare.
         "corpus/agentx_reconstruction.py",
         "corpus/trace_text.py",
         "corpus/rust/src/lib.rs"),
    ),
}

# HEAD may still contain moved or removed paths. Report their original responsibilities.
HEAD_PATHS = {
    "app/results.py": "application",
    "app/results_statistics.py": "application",
    "plugins/exporter/sweep_capacity.py": "application",
    "app/results_observation.py": "integration",
    "app/nsight.py": "integration",
    "runtime/observation_export.py": "integration",
}


def _source(path):
    return path.suffix in {".py", ".pyi", ".sql", ".go", ".rs"} and not path.name.endswith("_test.go") and "target" not in path.parts and "tests" not in path.parts


def _category(path, concrete):
    for category, (_, paths) in NON_CORE.items():
        if path.as_posix() in paths:
            return category
    if any(parent in concrete for parent in path.parents):
        return "plugin"
    return "core"


def _counts(files, concrete):
    counts = Counter()
    for path, lines in files.items():
        counts[_category(path, concrete)] += lines
    return counts


def _head_files(root):
    result = subprocess.run(
        ["git", "archive", "HEAD", "perf_benchmark"], cwd=root.parent,
        capture_output=True, check=False,
    )
    if result.returncode:
        return None  # Source archives without Git history have no comparison baseline.
    with tarfile.open(fileobj=BytesIO(result.stdout)) as archive:
        files = {}
        for member in archive.getmembers():
            path = Path(member.name).relative_to("perf_benchmark")
            if member.isfile() and _source(path):
                source = archive.extractfile(member)
                assert source is not None
                with source:
                    files[path] = len(source.read().decode().splitlines())
        return files


def _budget_status(total):
    return "over_soft_limit" if total > SOFT_LIMIT else "ok"


def test_core_physical_line_budget(pytestconfig):
    root = Path(__file__).resolve().parents[2] / "perf_benchmark"
    registry = create_registry()
    concrete = {
        Path(*registry.resolve(stage, name).factory.__module__.split(".")[1:4])
        for stage in registry.STAGES
        for name in registry.names(stage)
    }
    files = {
        path.relative_to(root): len(path.read_text().splitlines())
        for path in root.rglob("*") if path.is_file() and _source(path)
    }
    exclusions = [path for _, paths in NON_CORE.values() for path in paths]
    assert len(exclusions) == len(set(exclusions)), "overlapping non-core classifications"
    assert all(Path(path) in files for path in exclusions), "stale non-core file classification"
    counts = _counts(files, concrete)
    head = _head_files(root)
    baseline = _counts(head, concrete) if head is not None else None
    if head is not None:
        for path, category in HEAD_PATHS.items():
            lines = head.get(Path(path), 0)
            baseline["core"] -= lines
            baseline[category] += lines
    status = _budget_status(counts["core"])
    report = [f"core size: {status} (soft_limit={SOFT_LIMIT})"]
    for category in ("core", *NON_CORE, "plugin"):
        delta = f"{counts[category] - baseline[category]:+d}" if baseline is not None else "unavailable"
        report.append(f"{category}={counts[category]} (delta vs HEAD, current rules: {delta})")
    report.append(f"all production source={sum(counts.values())}")
    reporter = pytestconfig.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_line("\n" + "\n".join(report))


@pytest.mark.parametrize("path", [
    "app/new_ui/widget.py", "hooks/new_hook.py", "runtime/new_transport.go",
    "plugins/shared.py", "plugins/executor/unregistered/client.py", "new_area/worker.sql",
    "runtime/observation.py", "core/observation.py", "pipeline/contracts/observation.py",
    "runtime/http/rusthttp/src/new.rs", "new_area/worker.rs", "_native.pyi",
])
def test_unclassified_source_and_observation_lifecycle_remain_core(path):
    assert _category(Path(path), {Path("plugins/executor/openai_chat")}) == "core"


def test_concrete_implementations_have_separate_counts():
    assert _category(Path("plugins/executor/openai_chat/rust/src/lib.rs"),
                     {Path("plugins/executor/openai_chat")}) == "plugin"
    assert _category(Path("integrations/observation_export.py"), set()) == "integration"
    assert _category(Path("hooks/request_parameters.py"), set()) == "hook"


@pytest.mark.parametrize("total,status", [
    (10501, "ok"), (10999, "ok"), (11000, "ok"),
    (11001, "over_soft_limit"), (100000, "over_soft_limit"),
])
def test_budget_boundaries(total, status):
    assert _budget_status(total) == status


def test_over_soft_limit_reports_without_failure_or_warning(monkeypatch, recwarn):
    reports = []
    reporter = SimpleNamespace(write_line=reports.append)
    config = SimpleNamespace(pluginmanager=SimpleNamespace(get_plugin=lambda _: reporter))
    monkeypatch.setitem(globals(), "_counts", lambda *_: Counter(core=SOFT_LIMIT + 1))

    test_core_physical_line_budget(config)

    assert "core size: over_soft_limit (soft_limit=11000)" in reports[0]
    assert "core=11001" in reports[0]
    assert not recwarn


def test_rust_production_and_test_source_boundaries():
    assert _source(Path("runtime/http/rusthttp/src/http.rs"))
    assert _source(Path("plugins/executor/openai_chat/rust/src/decoder.rs"))
    assert not _source(Path("runtime/http/rusthttp/tests/http.rs"))
    assert not _source(Path("target/debug/build/generated.rs"))
