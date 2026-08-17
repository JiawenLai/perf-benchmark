from __future__ import annotations

from pathlib import Path

from perf_benchmark.cli import main
from perf_benchmark.config import DatasetConfig
from perf_benchmark.cli.commands.dataset_stats import (
    DatasetStatsReport,
    prepare_and_analyze,
    render_html,
    standalone_stats_inputs,
)
from perf_benchmark.scheduling.models import FixedConcurrencyConfig


def test_openai_dataset_stats_are_bounded_and_report_lengths(
    tmp_path: Path, write_jsonl, openai_rows
) -> None:
    source = write_jsonl("requests.jsonl", openai_rows)
    report = prepare_and_analyze(
        DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        FixedConcurrencyConfig(concurrency=1),
        global_seed=2024,
        max_samples=2,
    )

    assert report.units == 3
    assert report.rejected == 0
    assert report.distributions["input_len"].count == 3
    assert report.distributions["input_len"].sampled == 2
    assert report.distributions["input_len"].minimum == 4
    assert report.distributions["output_len"].maximum == 4
    assert report.distributions["turns"].mean == 1
    assert report.session_population == 3
    assert report.distributions["first_turn_len"].count == 3
    assert report.distributions["system_prompt_count"].mean == 0
    assert report.distributions["turn_growth"].count == 0
    assert report.analysis["algorithm"] == "dataset-stats-v2"
    assert len(report.analysis["input_fingerprint"]) == 64
    assert report.preparation["counts"] == {
        "accepted_canonical_records": 3,
        "executable_session_population": 0,
        "rejected_records": 0,
        "request_projection_candidates": 3,
        "source_rows": 3,
        "source_session_population": 0,
    }
    assert report.preparation["source_provenance"]["provider"] == "local"
    assert report.preparation["rejections"] == {"count": 0, "sample": []}


def test_dataset_analysis_artifact_is_versioned_and_stable(tmp_path: Path, write_jsonl, openai_rows) -> None:
    from perf_benchmark.datasets.preparation.analysis import (
        load_analysis_artifact,
        write_analysis_artifact,
    )

    source = write_jsonl("requests.jsonl", openai_rows)
    report = prepare_and_analyze(
        DatasetConfig(path=source, profile="openai-messages", work_dir=tmp_path / "work"),
        FixedConcurrencyConfig(concurrency=1),
        global_seed=2024,
    )
    first = report.analysis_artifact()
    destination = tmp_path / "analysis.json"
    second = write_analysis_artifact(report, destination)

    assert first == second
    assert first["schema_version"] == "dataset-analysis-v1"
    assert report.analysis["artifact_identity"] == first["artifact_identity"]
    assert load_analysis_artifact(destination)["artifact_identity"] == first["artifact_identity"]


def test_stats_html_and_standalone_adapter_recipe(tmp_path: Path, write_jsonl) -> None:
    source = write_jsonl(
        "openqa.jsonl",
        [{"question": "2+2?", "human_answers": ["4"], "chatgpt_answers": ["4"]}],
    )
    output = tmp_path / "stats.html"

    assert (
        main(
            [
                "stats",
                "--dataset-path",
                str(source),
                "--dataset-profile",
                "openqa",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert output.exists()
    rendered = output.read_text(encoding="utf-8")
    assert "input_len" in rendered
    assert "openqa.jsonl" in rendered


def test_stats_report_html_escapes_source(tmp_path: Path) -> None:
    from perf_benchmark.cli.commands.dataset_stats import DatasetStatsReport, DistributionSummary

    report = DatasetStatsReport(
        "<unsafe>",
        1,
        0,
        {"turns": DistributionSummary(1, 1, 1, 1, 1.0, 1.0, 1.0, 1.0)},
    )
    output = render_html(report, tmp_path / "report.html")

    assert "&lt;unsafe&gt;" in output.read_text(encoding="utf-8")


def test_stats_direct_inputs_use_canonical_profile_and_unit_kind(tmp_path: Path) -> None:
    dataset, workload = standalone_stats_inputs(
        tmp_path / "dataset.jsonl", "openai-messages", unit_kind="independent"
    )

    assert dataset.profile == "openai-messages"
    assert workload.kind == "fixed-concurrency"


def test_stats_config_projects_only_dataset_and_unit_kind(
    tmp_path: Path, write_jsonl, capsys
) -> None:
    source = write_jsonl(
        "openqa.jsonl",
        [{"question": "2+2?", "human_answers": ["4"], "chatgpt_answers": ["4"]}],
    )
    case = tmp_path / "case.yaml"
    case.write_text(
        f"""
dataset:
  path: {source}
  work_dir: work
  profile: openqa
stats:
  unit_kind: independent
""",
        encoding="utf-8",
    )

    assert main(["stats", "--config", str(case), "--no-html"]) == 0
    payload = __import__("json").loads(capsys.readouterr().out)
    assert payload["units"] == 1
    assert payload["source"].endswith("openqa.jsonl")


def test_stats_config_uses_the_top_level_global_seed(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "openqa.jsonl"
    source.touch()
    case = tmp_path / "case.yaml"
    case.write_text(
        f"seed: 19\ndataset:\n  path: {source}\n"
        "  profile: openqa\n  work_dir: work\n",
        encoding="utf-8",
    )
    captured = {}

    def capture(dataset, _workload, *, global_seed, max_samples):
        captured["global_seed"] = global_seed
        return DatasetStatsReport(str(dataset.path), 0, 0, {})

    monkeypatch.setattr(
        "perf_benchmark.cli.commands.dataset_stats.prepare_and_analyze", capture
    )

    assert main(["stats", "--config", str(case), "--no-html"]) == 0
    assert captured["global_seed"] == 19
    assert __import__("json").loads(capsys.readouterr().out)["units"] == 0


def test_direct_stats_applies_set_before_direct_values(tmp_path: Path, monkeypatch, capsys) -> None:
    source = tmp_path / "openqa.jsonl"
    source.touch()
    captured = {}

    def capture(dataset, _workload, *, global_seed, max_samples):
        captured["dataset"] = dataset
        captured["global_seed"] = global_seed
        return DatasetStatsReport(str(source), 0, 0, {})

    monkeypatch.setattr(
        "perf_benchmark.cli.commands.dataset_stats.prepare_and_analyze", capture
    )

    assert main(
        [
            "stats",
            "--dataset-path",
            str(source),
            "--dataset-profile",
            "openqa",
            "--set",
            "dataset.memory_budget_mb=256",
        ]
    ) == 0
    assert captured["dataset"].memory_budget_mb == 256
    assert captured["global_seed"] == 2024
    assert __import__("json").loads(capsys.readouterr().out)["units"] == 0
