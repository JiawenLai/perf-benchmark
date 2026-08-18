from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

from perf_benchmark import __version__
from perf_benchmark.config import EffectiveConfig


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
        ROOT / "helm/perf-benchmark/Chart.yaml",
        ROOT / "helm/perf-benchmark/templates/deployment.yaml",
        ROOT / "helm/perf-benchmark/values-amd64.yaml",
        ROOT / "helm/perf-benchmark/values-arm64.yaml",
    )
    text = "\n".join(path.read_text(encoding="utf-8") for path in required)

    assert all(path.is_file() for path in required)
    assert "COPY perf_benchmark ./perf_benchmark" in text
    assert "COPY repository ./repository" in text
    assert "COPY docs ./docs" in text
    assert "docker build" in text
    assert "--platform" in text
    assert "docker save" in text
    assert "/app/repository/tokenizer" in text
    assert 'ENTRYPOINT ["perf-benchmark"]' in text
    assert "initContainers:" in text
    assert "mkdir -p /data/output /data/logs /data/resources/datasets /data/resources/tokenizer" in text
    assert "PERF_RESOURCE_CACHE=/data/resources" in text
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
    assert not (ROOT / "perf-benchmark.spec").exists()
    assert "pyinstaller" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()


def test_package_and_chart_versions_match() -> None:
    with (ROOT / "pyproject.toml").open("rb") as stream:
        project_version = tomllib.load(stream)["project"]["version"]
    chart = (ROOT / "helm/perf-benchmark/Chart.yaml").read_text(encoding="utf-8")

    assert project_version == __version__ == "0.4.0"
    assert re.search(r"^version: 0\.4\.0$", chart, re.MULTILINE)
    assert re.search(r'^appVersion: "0\.4\.0"$', chart, re.MULTILINE)


def test_bundled_dataset_corpora_are_in_release_manifests() -> None:
    package_config = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pack = (ROOT / "pack.sh").read_text(encoding="utf-8")

    assert "[tool.setuptools.data-files]" in package_config
    assert '"repository/datasets"' in package_config
    assert '"repository/tokenizer/qwen3-5"' in package_config
    for name in ("pg1184.txt", "shakespeare.txt"):
        assert (ROOT / "repository/datasets" / name).is_file()
        assert f"/app/repository/datasets/{name}" in pack


def test_release_architectures_have_distinct_images_and_helm_defaults() -> None:
    pack = (ROOT / "pack.sh").read_text(encoding="utf-8")

    for arch in ("amd64", "arm64"):
        values = (ROOT / f"helm/perf-benchmark/values-{arch}.yaml").read_text(encoding="utf-8")
        assert f'tag: "0.4.0-{arch}"' in values
        assert f"kubernetes.io/arch: {arch}" in values
        assert f"build_image {arch}" in pack
        assert f"package_chart {arch}" in pack


def test_container_failure_smoke_fixture_is_bounded_and_offline() -> None:
    fixture = ROOT / "tests/fixtures/container_smoke"
    config = yaml.safe_load((fixture / "case.yaml").read_text(encoding="utf-8"))

    assert config["target"]["base_url"] == "http://127.0.0.1:9"
    assert "api_key" not in config["target"]
    assert config["trials"]["concurrencies"] == 1
    assert len((fixture / "data.jsonl").read_text(encoding="utf-8").splitlines()) == 1
    assert EffectiveConfig.model_validate(config).results.database == Path(
        "/data/output/unreachable-smoke.db"
    )
