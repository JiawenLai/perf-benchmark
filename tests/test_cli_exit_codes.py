from __future__ import annotations

import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import perf_benchmark.cli.runtime as cli
import perf_benchmark.cli.entrypoint as entrypoint
from perf_benchmark.cli.direct_config import config_argument_schemas


def _successful_result():
    summary = SimpleNamespace(
        succeeded=1,
        failed=0,
        sweep_guard=SimpleNamespace(passed=True),
        sweep_qualified=True,
    )
    return SimpleNamespace(
        run_id="run",
        trials=(SimpleNamespace(summary=summary),),
        result_db=None,
    )


def test_cli_does_not_expose_dataset_preprocessing_commands() -> None:
    parser = cli.build_parser()
    subparsers = next(
        action for action in parser._actions if isinstance(action, cli.argparse._SubParsersAction)
    )

    assert {
        "normalize",
        "convert-longbench",
        "convert-zhuge-loogle",
        "profile-system-prompts",
        "match-system-prompts",
        "resample-xlsx",
        "schema",
        "validate",
        "discover-comparisons",
        "reproject",
    }.isdisjoint(subparsers.choices)


def test_run_does_not_expose_resume_option() -> None:
    parser = cli.build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--resume-run-id", "old-run"])


def test_cli_exposes_exactly_four_commands() -> None:
    parser = cli.build_parser()
    subparsers = next(
        action for action in parser._actions if isinstance(action, cli.argparse._SubParsersAction)
    )

    assert set(subparsers.choices) == {"run", "stats", "export", "sync"}


@pytest.mark.parametrize("command", ("run", "stats", "export", "sync"))
def test_operational_options_are_accepted_after_each_subcommand(command: str) -> None:
    parser = cli.build_parser()
    required = {
        "run": ["--help-config"],
        "stats": ["--dataset-path", "data.jsonl", "--dataset-adapter", "openqa"],
        "export": ["--db", "results.db", "--run-id", "run", "--output", "out.html"],
        "sync": ["--db-file", "results.db"],
    }[command]

    args = parser.parse_args(
        [command, *required, "--debug", "--log-file", "perf.log", "--log-max-bytes", "10"]
    )

    assert args.debug is True
    assert args.log_file == "perf.log"


def test_debug_flag_configures_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    configured = {}
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **values: configured.update(values))
    config = SimpleNamespace(
        results=SimpleNamespace(reporters=()),
    )
    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(
        cli,
        "run_with_console",
        lambda _config, _runner: _successful_result(),
    )

    assert cli.main(["run", "--config", "config.toml", "--debug"]) == 0
    assert configured["level"] == logging.DEBUG


def test_console_entrypoint_has_no_startup_logo(monkeypatch, capsys) -> None:
    monkeypatch.setattr(entrypoint, "main", lambda: print("cli-started") or 0)

    assert entrypoint.console_main() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out == "cli-started\n"


def test_console_entrypoint_persists_debug_logs_and_rotates(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    log_path = tmp_path / "nested" / "perf.log"
    before_handlers = logging.getLogger().handlers[:]
    before_level = logging.getLogger().level

    def emit_logs() -> int:
        logger = logging.getLogger("test.safe-events")
        for index in range(30):
            logger.debug("event_type=request_completed sequence=%s phase=steady", index)
        return 0

    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(cli, "_run_config", lambda _config: emit_logs())
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "perf-benchmark",
            "run",
            "--config",
            "case.toml",
            "--debug",
            "--log-file",
            str(log_path),
            "--log-max-bytes",
            "180",
            "--log-backup-count",
            "2",
        ],
    )
    try:
        assert entrypoint.console_main() == 0
        assert log_path.exists()
        backups = tuple(log_path.parent.glob("perf.log.*"))
        assert 1 <= len(backups) <= 2
        text = "".join(path.read_text(encoding="utf-8") for path in (log_path, *backups))
        assert "event_type=request_completed" in text
        assert "prompt" not in text and "Authorization" not in text
    finally:
        for handler in logging.getLogger().handlers:
            handler.close()
        logging.getLogger().handlers[:] = before_handlers
        logging.getLogger().setLevel(before_level)


def test_console_entrypoint_uses_perf_log_dir_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    log_path = tmp_path / "logs" / "perf-benchmark.log"
    before_handlers = logging.getLogger().handlers[:]
    before_level = logging.getLogger().level

    def emit_logs() -> int:
        logging.getLogger("test.default-log").info("default log destination")
        return 0

    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(cli, "_run_config", lambda _config: emit_logs())
    monkeypatch.setenv("PERF_LOG_DIR", str(log_path.parent))
    monkeypatch.setattr(sys, "argv", ["perf-benchmark", "run", "--config", "case.toml"])
    try:
        assert entrypoint.console_main() == 0
        assert "default log destination" in log_path.read_text(encoding="utf-8")
    finally:
        for handler in logging.getLogger().handlers:
            handler.close()
        logging.getLogger().handlers[:] = before_handlers
        logging.getLogger().setLevel(before_level)


@pytest.mark.parametrize(
    ("succeeded", "failed", "guard_passed", "sweep_qualified", "expected"),
    (
        (1, 0, True, True, 0),
        (1, 0, False, True, 3),
        (1, 0, True, False, 3),
        (0, 1, True, True, 4),
        (0, 0, True, True, 4),
    ),
)
def test_run_exit_code_reflects_trial_outcome(
    monkeypatch: pytest.MonkeyPatch,
    succeeded: int,
    failed: int,
    guard_passed: bool,
    sweep_qualified: bool,
    expected: int,
) -> None:
    async def run_benchmark(_config):
        summary = SimpleNamespace(
            succeeded=succeeded,
            failed=failed,
            sweep_guard=SimpleNamespace(passed=guard_passed),
            sweep_qualified=sweep_qualified,
        )
        return SimpleNamespace(trials=(SimpleNamespace(summary=summary),))

    config = SimpleNamespace(results=SimpleNamespace(reporters=()))
    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr(cli, "run_benchmark", run_benchmark)

    assert cli.main(["run", "--config", "config.yaml"]) == expected


def test_persisted_sweep_point_qualification_is_authoritative_for_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    summary = SimpleNamespace(
        succeeded=1,
        failed=0,
        sweep_guard=SimpleNamespace(passed=False),
        sweep_qualified=False,
    )
    result = SimpleNamespace(
        run_id="run",
        result_db="results.db",
        trials=(SimpleNamespace(summary=summary),),
    )
    monkeypatch.setattr(cli, "run_with_console", lambda _config, _runner: result)
    monkeypatch.setattr(
        cli,
        "iter_sweep_point_evidence",
        lambda *_args, **_kwargs: iter((SimpleNamespace(point_qualified=True),)),
    )

    assert cli._run_config(object()) == 0


def test_validation_error_returns_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def reject(*_args, **_kwargs):
        raise ValueError("invalid configuration")

    monkeypatch.setattr(cli, "load_effective_config", reject)

    assert cli.main(["run", "--config", "config.yaml"]) == 2
    assert capsys.readouterr().err == "invalid configuration\n"


def test_missing_config_returns_two(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["run", "--config", "missing-config.toml"]) == 2
    assert "missing-config.toml" in capsys.readouterr().err


def test_unknown_value_error_is_a_command_failure(monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "run_export", lambda _args: (_ for _ in ()).throw(ValueError("bug")))

    assert cli.main(["export", "--db", "x.db", "--run-id", "run"]) == 1
    assert "command failed: bug" in capsys.readouterr().err


def test_unknown_error_redacts_runtime_secrets(monkeypatch, capsys) -> None:
    key = "ultra-private-runtime-key"
    monkeypatch.setenv("PERF_TARGET_API_KEY", key)
    monkeypatch.setattr(
        cli,
        "run_export",
        lambda _args: (_ for _ in ()).throw(RuntimeError(f"failure for {key}")),
    )

    assert cli.main(["export", "--db", "x.db", "--run-id", "run", "--debug"]) == 1
    assert key not in capsys.readouterr().err


def test_invalid_logging_bounds_are_input_errors(capsys) -> None:
    assert cli.main(["run", "--help-config", "--log-max-bytes", "0"]) == 2
    assert "log-max-bytes" in capsys.readouterr().err


def test_keyboard_interrupt_returns_one_hundred_thirty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "load_effective_config", interrupt)

    assert cli.main(["run", "--config", "config.yaml"]) == 130


def test_run_exposes_curated_options_instead_of_the_full_schema() -> None:
    parser = cli.build_parser()
    run_parser = next(
        action.choices["run"]
        for action in parser._actions
        if isinstance(action, cli.argparse._SubParsersAction)
    )
    options = {
        option
        for action in run_parser._actions
        for option in action.option_strings
    }

    assert "--base-url" in options
    assert "--dataset-path" in options
    assert "--concurrency" in options
    assert "--target-base-url" not in options
    assert "--selection-measured-count" not in options
    assert "--api-key" not in options
    assert len(options) < len(config_argument_schemas())


def test_help_config_filters_sections_and_rejects_unknown_section(capsys) -> None:
    assert cli.main(["run", "--help-config", "dataset"]) == 0
    output = capsys.readouterr().out
    assert "dataset.path" in output
    assert "target.base_url" not in output

    assert cli.main(["run", "--help-config", "missing"]) == 2
    assert "unknown configuration section" in capsys.readouterr().err


def test_help_config_lists_union_kinds_and_conditional_requirements(capsys) -> None:
    assert cli.main(["run", "--help-config", "workload"]) == 0
    output = capsys.readouterr().out
    for kind in (
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
    ):
        assert kind in output
    assert "workload.concurrency" in output
    assert "required for matching variant" in output

    assert cli.main(["run", "--help-config", "dataset"]) == 0
    output = capsys.readouterr().out
    assert "dataset.cache_policy: reuse | run-scoped; default: 'reuse'" in output
    assert "dataset.tokenizer: LocalTokenizerConfig | AutoTokenizerConfig | null" in output


def test_set_cannot_inject_target_api_key(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data.jsonl").touch()

    assert cli.main(
        [
            "run",
            "--base-url",
            "http://localhost",
            "--dataset-path",
            "data.jsonl",
            "--work-dir",
            "work",
            "--workload-kind",
            "fixed-concurrency",
            "--concurrency",
            "1",
            "--result-db",
            "result.db",
            "--set",
            "target.api_key=ultra-private-marker",
        ]
    ) == 2
    captured = capsys.readouterr()
    assert "api_key" in captured.err
    assert "ultra-private-marker" not in captured.err


def test_direct_cli_can_build_config_without_toml(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "data.jsonl").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        cli,
        "run_with_console",
        lambda _config, _runner: _successful_result(),
    )

    assert (
        cli.main(
            [
                "run",
                "--base-url",
                "http://127.0.0.1:8000",
                "--dataset-path",
                "data.jsonl",
                "--work-dir",
                "work",
                "--workload-kind",
                "fixed-concurrency",
                "--concurrency",
                "4",
                "--result-db",
                "results/run.db",
                "--metadata",
                "cpu=Intel Xeon",
                "gpu=NVIDIA H20",
                "gpu_count=8",
                "engine=vllm",
            ]
        )
        == 0
    )


def test_direct_cli_overrides_set_and_toml(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dataset = tmp_path / "data.jsonl"
    dataset.write_text("", encoding="utf-8")
    config = tmp_path / "case.toml"
    config.write_text(
        f"""
[target]
base_url = "http://127.0.0.1:8000"

[dataset]
path = {str(dataset)!r}
work_dir = {str(tmp_path / 'work')!r}

[dataset.adapter]
kind = "openai-messages"

[workload]
kind = "fixed-concurrency"
concurrency = 1

[results]
database = {str(tmp_path / 'result.db')!r}
""",
        encoding="utf-8",
    )
    captured = {}

    def capture(value) -> int:
        captured["config"] = value
        return 0

    monkeypatch.setattr(cli, "_run_config", capture)

    assert (
        cli.main(
            [
                "run",
                "--config",
                str(config),
                "--set",
                "workload.concurrency=2",
                "--concurrency",
                "3",
            ]
        )
        == 0
    )
    assert captured["config"].workload.concurrency == 3
