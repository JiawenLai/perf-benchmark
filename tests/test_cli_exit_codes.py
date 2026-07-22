from __future__ import annotations

import logging
import sys
from types import SimpleNamespace

import pytest

import perf_benchmark.cli as cli
import perf_benchmark.entrypoint as entrypoint


def test_debug_flag_configures_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    configured = {}
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **values: configured.update(values))
    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: object())

    assert cli.main(["--debug", "validate", "--config", "config.toml"]) == 0
    assert configured["level"] == logging.DEBUG


def test_debug_flag_precedes_legacy_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    configured = {}
    parsed = object()
    monkeypatch.setattr(cli.logging, "basicConfig", lambda **values: configured.update(values))
    monkeypatch.setattr(cli, "parse_legacy_cli", lambda values, **_kwargs: (values, parsed))
    monkeypatch.setattr(cli, "_run_config", lambda config: 0 if config[1] is parsed else 1)

    assert cli.main(["--debug", "dynamic", "--base-url", "http://localhost"]) == 0
    assert configured["level"] == logging.DEBUG


def test_console_entrypoint_prints_logo_before_cli(monkeypatch, capsys) -> None:
    monkeypatch.setattr(entrypoint, "main", lambda: print("cli-started") or 0)

    assert entrypoint.console_main() == 0
    captured = capsys.readouterr()
    assert captured.err.startswith(",-.----.")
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

    monkeypatch.setattr(entrypoint, "main", emit_logs)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "perf-benchmark",
            "--debug",
            "--log-file",
            str(log_path),
            "--log-max-bytes",
            "180",
            "--log-backup-count",
            "2",
            "run",
            "--config",
            "case.toml",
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


@pytest.mark.parametrize(
    ("succeeded", "failed", "slo_passed", "expected"),
    ((1, 0, True, 0), (1, 0, False, 3), (0, 1, True, 4)),
)
def test_run_exit_code_reflects_trial_outcome(
    monkeypatch: pytest.MonkeyPatch,
    succeeded: int,
    failed: int,
    slo_passed: bool,
    expected: int,
) -> None:
    async def run_benchmark(_config):
        summary = SimpleNamespace(
            succeeded=succeeded,
            failed=failed,
            sla=SimpleNamespace(passed=slo_passed),
        )
        return SimpleNamespace(trials=(SimpleNamespace(summary=summary),))

    monkeypatch.setattr(cli, "load_effective_config", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(cli, "run_benchmark", run_benchmark)

    assert cli.main(["run", "--config", "config.yaml"]) == expected


def test_validation_error_returns_two(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def reject(*_args, **_kwargs):
        raise ValueError("invalid configuration")

    monkeypatch.setattr(cli, "load_effective_config", reject)

    assert cli.main(["validate", "--config", "config.yaml"]) == 2
    assert capsys.readouterr().err == "invalid configuration\n"


def test_missing_config_returns_two(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["validate", "--config", "missing-config.toml"]) == 2
    assert "missing-config.toml" in capsys.readouterr().err


def test_keyboard_interrupt_returns_one_hundred_thirty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def interrupt(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "load_effective_config", interrupt)

    assert cli.main(["run", "--config", "config.yaml"]) == 130
