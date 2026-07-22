from __future__ import annotations

import re
from pathlib import Path

import toml

from perf_benchmark import __version__


ROOT = Path(__file__).parents[1]
LEGACY_ASSETS = {
    "Dockerfile",
    "pack.sh",
    "model_perf.spec",
    "perf-benchmark.spec",
    "helm/model-perf/",
    "scripts/analyze_system_prompt_distribution.py",
    "scripts/assign_swe_token_names_openai.py",
    "scripts/convert_to_openai_messages.py",
    "scripts/desensitize_system_prompt.py",
    "scripts/find_comparison_pairs.py",
    "scripts/fix_missing_tool_parameters.py",
    "scripts/gen_exports.py",
    "scripts/gen_formal_report.py",
    "scripts/gen_report_md.py",
    "scripts/gen_sh.py",
    "scripts/gen_slo_summary.py",
    "scripts/generate_sznsh_500.py",
    "scripts/match_swe_bench_distribution.py",
    "scripts/preprocess_longbench.py",
    "scripts/sqlite_to_mysql.py",
    "scripts/zhuge_to_loogle.py",
}


def test_every_legacy_release_or_script_asset_has_a_migration_decision() -> None:
    text = (ROOT / "bluemap/legacy_repository_artifacts.md").read_text(encoding="utf-8")
    documented = set(
        re.findall(r"`((?:Dockerfile|pack\.sh|[^`]*\.spec|helm/[^`]+/|scripts/[^`]+\.py))`", text)
    )

    assert documented == LEGACY_ASSETS


def test_release_assets_are_package_native_and_do_not_embed_credentials() -> None:
    required = (
        ROOT / "Dockerfile",
        ROOT / "pack.sh",
        ROOT / "perf-benchmark.spec",
        ROOT / "helm/perf-benchmark/Chart.yaml",
        ROOT / "helm/perf-benchmark/templates/deployment.yaml",
    )
    text = "\n".join(path.read_text(encoding="utf-8") for path in required)

    assert all(path.is_file() for path in required)
    assert "perf_benchmark/__main__.py" in text
    assert "perf_benchmark/results/reporting/report_template.html" in text
    assert "perf_benchmark/repository/tokenizer" in text
    assert 'ENTRYPOINT ["perf-benchmark"]' in text
    assert "initContainers:" in text
    assert "mkdir -p /data/output /data/logs" in text
    assert "name: perf-benchmark" in text
    chart_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (ROOT / "helm/perf-benchmark").rglob("*")
        if path.is_file() and not path.name.startswith(".")
    )
    assert "model-perf" not in chart_text
    assert set(re.findall(r'include "([^"]+)"', chart_text)) <= set(
        re.findall(r'define "([^"]+)"', chart_text)
    )
    assert not re.search(r"(?i)(password|api_key)\s*[:=]\s*['\"]?[^$\s{'\"]+", text)
    compile((ROOT / "perf-benchmark.spec").read_text(encoding="utf-8"), "spec", "exec")


def test_package_and_chart_versions_match() -> None:
    project_version = toml.load(ROOT / "pyproject.toml")["project"]["version"]
    chart = (ROOT / "helm/perf-benchmark/Chart.yaml").read_text(encoding="utf-8")

    assert project_version == __version__ == "0.4.0"
    assert re.search(r"^version: 0\.4\.0$", chart, re.MULTILINE)
    assert re.search(r'^appVersion: "0\.4\.0"$', chart, re.MULTILINE)


def test_container_failure_smoke_fixture_is_bounded_and_offline() -> None:
    fixture = ROOT / "tests/fixtures/container_smoke"
    config = toml.load(fixture / "case.toml")

    assert config["target"]["base_url"] == "http://127.0.0.1:9"
    assert config["target"]["api_key"] == ""
    assert config["workload"] == {"kind": "fixed-concurrency", "concurrency": 1}
    assert len((fixture / "data.jsonl").read_text(encoding="utf-8").splitlines()) == 1
