from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
import toml

from perf_benchmark import __version__
from perf_benchmark.config import (
    FixedConcurrencyConfig,
    FixedActiveSessionsConfig,
    HistoricalReplayConfig,
    LegacyClientLanesConfig,
    RequestRateConfig,
    load_effective_config,
)
from perf_benchmark.config.legacy import (
    LegacyConfigError,
    LegacyConfigTranslator,
    parse_legacy_cli,
)
from perf_benchmark.cli import main


def _legacy_config() -> dict:
    return {
        "api": {
            "base_url": "http://127.0.0.1:8000",
            "endpoint": "/v1/chat/completions",
            "api_key": "secret",
            "model": "model-a",
            "response_mode": "openai-chat",
            "disable_stream": True,
            "time_out": 30,
        },
        "benchmark": {"mode": "dynamic", "seed": 17},
        "dynamic_test": {
            "dynamic_max_concurrency": 4,
            "request_rate": float("inf"),
            "burstiness": 1.0,
        },
        "dataset": {
            "dataset_path": "fixtures/requests.jsonl",
            "dataset_type": "openai-messages",
            "shuffle": False,
            "num_prompts": 20,
        },
        "stats": {"goodput": ["ttft:<=500", "throughput:>=8"]},
        "save": {"result_dir": "results", "result_filename": "legacy-run"},
    }


@pytest.mark.parametrize(
    ("dynamic", "expected_type", "expected_kind"),
    [
        ({}, FixedConcurrencyConfig, "fixed-concurrency"),
        (
            {"request_rate": 12.5, "burstiness": 2.0},
            RequestRateConfig,
            "request-rate",
        ),
        (
            {"use_time_replay": True},
            HistoricalReplayConfig,
            "historical-replay",
        ),
    ],
)
def test_legacy_dynamic_modes_translate_to_typed_workloads(
    tmp_path: Path,
    dynamic: dict,
    expected_type: type,
    expected_kind: str,
) -> None:
    raw = _legacy_config()
    raw["dynamic_test"].update(dynamic)

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert isinstance(config.workload, expected_type)
    assert config.workload.kind == expected_kind
    assert config.dataset.path == tmp_path / "fixtures/requests.jsonl"
    assert config.dataset.work_dir == tmp_path / "results/workload-cache"
    assert config.sampling.count == 20
    assert config.target.stream is False
    assert config.output.result_db == tmp_path / "results/legacy-run.db"
    assert [criterion.metric for criterion in config.quality.goodput] == [
        "ttft_ms",
        "decode_throughput",
    ]
    if isinstance(config.workload, RequestRateConfig):
        assert config.workload.arrival == "gamma"
        assert config.workload.burstiness == 2.0


def test_legacy_multi_turn_maps_message_limits_and_client_capacity(
    tmp_path: Path,
) -> None:
    raw = _legacy_config()
    raw["benchmark"]["mode"] = "multi-turn"
    raw["dataset"].update(
        dataset_path="fixtures/sharegpt.json",
        dataset_type="multiturn-sharegpt",
        num_prompts=None,
    )
    raw["dynamic_test"]["request_rate"] = 2.5
    raw["multi_turn_test"] = {
        "num_clients": 3,
        "max_active_conversations": 9,
        "conversation_sampling": "round_robin",
        "skip_first_turn": True,
        "max_turns": 6,
    }

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert isinstance(config.workload, LegacyClientLanesConfig)
    assert config.workload.clients == 3
    assert config.workload.max_active_sessions_per_client == 3
    assert config.workload.per_client_request_rate == 2.5
    assert config.workload.conversation_sampling == "round-robin"
    assert config.workload.seed == 17
    assert config.workload.skip_first_turn is True
    assert config.workload.max_request_turns == 2
    assert config.dataset.builder == "conversation"
    assert config.dataset.adapter == "conversation-recipe"
    assert config.dataset.recipe == "sharegpt-multi"


def test_legacy_costrict_dataset_remains_valid_for_chat_protocol(
    tmp_path: Path,
) -> None:
    raw = _legacy_config()
    raw["dataset"].update(
        dataset_path="fixtures/costrict-records",
        dataset_type="costrict",
    )

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.target.protocol == "openai-chat"
    assert config.dataset.adapter == "costrict"
    assert config.dataset.format == "directory"


def test_legacy_per_user_replay_maps_to_bounded_session_replay(
    tmp_path: Path,
) -> None:
    raw = _legacy_config()
    raw["dynamic_test"].update(
        per_user_replay=True,
        use_time_replay=True,
        dynamic_max_concurrency=6,
        max_duration=120,
    )

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert isinstance(config.workload, FixedActiveSessionsConfig)
    assert config.workload.active_sessions == 6
    assert config.workload.max_in_flight_requests == 6
    assert config.workload.duration_s == 120
    assert config.workload.think_time.kind == "arrival-gap-approximation"
    assert config.workload.context.kind == "recorded"
    assert config.dataset.builder == "conversation"
    assert config.dataset.allow_user_key_fallback is True
    assert config.dataset.idle_gap_seconds > 10**20


@pytest.mark.parametrize(
    ("dataset_type", "adapter", "recipe"),
    [
        ("multiturn-loogle", "conversation-recipe", "loogle"),
        ("chatrag-multiturn", "conversation-recipe", "openai-conversation"),
        ("chatrag-per-turn", "openai-messages", None),
        ("time-replay", "time-replay", None),
    ],
)
def test_legacy_dataset_aliases_have_explicit_new_recipes(
    tmp_path: Path,
    dataset_type: str,
    adapter: str,
    recipe: str | None,
) -> None:
    raw = _legacy_config()
    if dataset_type != "chatrag-per-turn":
        raw["benchmark"]["mode"] = "multi-turn"
        raw["multi_turn_test"] = {"num_clients": 1}
    raw["dataset"]["dataset_type"] = dataset_type

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.dataset.adapter == adapter
    assert config.dataset.recipe == recipe


@pytest.mark.parametrize(
    ("dataset_type", "mode", "adapter", "recipe"),
    [
        ("alpaca", "dynamic", "mapped-chat", "alpaca"),
        ("code-review", "dynamic", "mapped-chat", "code-review"),
        ("costrict", "dynamic", "costrict", None),
        ("filtered", "dynamic", "mapped-chat", "filtered"),
        ("gsm8k", "dynamic", "mapped-chat", "gsm8k"),
        ("humaneval", "dynamic", "mapped-chat", "humaneval"),
        ("jsonkv", "dynamic", "mapped-chat", "jsonkv"),
        ("longbench_v1", "dynamic", "mapped-chat", "longbench_v1"),
        ("math500", "dynamic", "mapped-chat", "math500"),
        ("mbpp", "dynamic", "mapped-chat", "mbpp"),
        ("mediway", "dynamic", "mapped-chat", "mediway"),
        ("openai-messages", "dynamic", "openai-messages", None),
        ("openqa", "dynamic", "mapped-chat", "openqa"),
        ("sharegpt", "dynamic", "mapped-chat", "sharegpt-single"),
        ("sznsh", "dynamic", "mapped-chat", "sznsh"),
        ("time-replay", "dynamic", "time-replay", None),
        ("mt-bench", "multi-turn", "conversation-recipe", "mt-bench"),
        ("multiturn-loogle", "multi-turn", "conversation-recipe", "loogle"),
        ("multiturn-sharegpt", "multi-turn", "conversation-recipe", "sharegpt-multi"),
    ],
)
def test_every_supported_old_dataset_registration_has_a_typed_mapping(
    tmp_path: Path, dataset_type: str, mode: str, adapter: str, recipe: str | None
) -> None:
    raw = _legacy_config()
    raw["benchmark"]["mode"] = mode
    raw["dataset"]["dataset_type"] = dataset_type
    if mode == "multi-turn":
        raw["multi_turn_test"] = {"num_clients": 1}

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.dataset.adapter == adapter
    assert config.dataset.recipe == recipe


def test_legacy_fixed_output_length_becomes_a_dataset_policy(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["dynamic_test"]["dynamic_fixed_output_len"] = 96

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.dataset.fixed_output_tokens == 96


def test_legacy_warmup_ratio_becomes_typed_warmup(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["benchmark"]["warmup_num"] = 0.1

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.warmup is not None
    assert config.warmup.ratio == pytest.approx(0.1)


def test_legacy_single_length_pair_becomes_disk_selection_filter(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["dynamic_test"].update(input_len=[128], output_len=[32])

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.sampling.input_tokens_min == 128
    assert config.sampling.input_tokens_max == 128
    assert config.sampling.output_tokens_min == 32
    assert config.sampling.output_tokens_max == 32


def test_legacy_multi_length_sweep_becomes_typed_length_pairs(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["dynamic_test"].update(input_len=[128, 256], output_len=[32, 64])

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.sweep is not None
    assert config.sweep.length_pairs == ((128, 32), (256, 64))


def test_legacy_slo_and_goodput_become_typed_acc_search(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["dynamic_test"]["dynamic_max_concurrency"] = [1, 10, 20]
    raw["stop_strategy"] = {
        "stop_strategy": "slo",
        "stop_slo": ["ttft:1000", "throughput:7"],
        "slo_logic": "or",
    }

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.sweep is not None
    assert config.sweep.auto_tune is True
    assert config.sweep.stop_strategy == "acc"
    assert [(item.metric, item.operator) for item in config.quality.sla] == [
        ("ttft_mean", "<"),
        ("decode_throughput_mean", ">"),
    ]
    assert [item.metric for item in config.quality.acc] == [
        "ttft_mean",
        "decode_throughput_mean",
    ]
    assert config.quality.sla_logic == "all"


def test_legacy_disable_acc_keeps_binary_sla_tuning(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["dynamic_test"]["dynamic_max_concurrency"] = [1, 4]
    raw["stats"]["disable_acc"] = True

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.sweep is not None
    assert config.sweep.stop_strategy == "sla"


@pytest.mark.parametrize("field", ["model", "response_mode"])
def test_legacy_service_discovery_requires_explicit_migration(
    tmp_path: Path, field: str
) -> None:
    raw = _legacy_config()
    raw["api"].pop(field)

    with pytest.raises(LegacyConfigError, match="discovery is retired"):
        LegacyConfigTranslator(tmp_path).translate(raw)


@pytest.mark.parametrize("dataset_type", ["shakespeare", "random-rerank", "random-audio", "random-mm"])
def test_legacy_implicit_synthetic_aliases_fail_with_migration(
    tmp_path: Path, dataset_type: str
) -> None:
    raw = _legacy_config()
    raw["dataset"]["dataset_type"] = dataset_type

    with pytest.raises(LegacyConfigError, match="explicit bounded dataset"):
        LegacyConfigTranslator(tmp_path).translate(raw)


def test_legacy_per_user_ratio_warmup_rejects_lossy_translation(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["benchmark"]["warmup_num"] = 0.1
    raw["dynamic_test"]["per_user_replay"] = True

    with pytest.raises(LegacyConfigError, match="no lossless typed mapping"):
        LegacyConfigTranslator(tmp_path).translate(raw)


def test_legacy_toml_is_auto_detected_by_the_normal_config_loader(
    tmp_path: Path,
) -> None:
    raw = _legacy_config()
    path = tmp_path / "legacy.toml"
    path.write_text(toml.dumps(raw), encoding="utf-8")

    config = load_effective_config(path)

    assert isinstance(config.workload, FixedConcurrencyConfig)
    assert config.dataset.path == tmp_path / "fixtures/requests.jsonl"


def test_legacy_flat_cli_uses_the_same_translation_contract(tmp_path: Path) -> None:
    config = parse_legacy_cli(
        [
            "dynamic",
            "--base-url",
            "http://127.0.0.1:8000",
            "--model",
            "model-a",
            "--dataset-path",
            "requests.jsonl",
            "--dataset-type",
            "openai-messages",
            "--max-concurrency",
            "3",
            "--request-rate",
            "25",
            "--num-prompts",
            "40",
            "--disable-stream",
            "--result-dir",
            "artifacts",
        ],
        base_dir=tmp_path,
    )

    assert isinstance(config.workload, RequestRateConfig)
    assert config.workload.max_in_flight_requests == 3
    assert config.workload.request_rate == 25
    assert config.sampling.count == 40
    assert config.output.result_db == tmp_path / "artifacts/model_performance.db"


def test_legacy_flat_cli_preserves_typed_sweep_quality_and_metadata(tmp_path: Path) -> None:
    config = parse_legacy_cli(
        [
            "dynamic", "--base-url", "http://127.0.0.1:8000", "--model", "m",
            "--dataset-path", "requests.jsonl", "--max-concurrency", "1", "8",
            "--num-prompts", "20", "--input-len", "128", "--output-len", "32",
            "--warmup-num", "0.1", "--disable-thinking", "--logprobs", "2",
            "--goodput", "P90_TTFT:<=500", "--stop-strategy", "acc",
            "--metadata", "case_id=flat", "owner=qa",
        ],
        base_dir=tmp_path,
    )

    assert config.sweep is not None
    assert config.sweep.length_pairs == ((128, 32),)
    assert config.warmup is not None and config.warmup.ratio == pytest.approx(0.1)
    assert config.target.extra_body["disable_thinking"] is True
    assert config.target.extra_body["logprobs"] == 2
    assert config.quality.acc[0].metric == "ttft_p90"
    assert config.metadata == {"case_id": "flat", "owner": "qa"}


def test_legacy_disable_warm_overrides_warmup_count(tmp_path: Path) -> None:
    config = parse_legacy_cli(
        [
            "dynamic", "--base-url", "http://127.0.0.1:8000", "--model", "m",
            "--max-concurrency", "2", "--warmup-num", "10", "--disable-warm",
        ],
        base_dir=tmp_path,
    )

    assert config.warmup is None


@pytest.mark.parametrize(
    ("flag", "message"),
    [
        ("--profile", "profiling is retired"),
        ("--disable-save-result", "cannot be disabled"),
        ("--enable-shared-prefix", "shared-prefix generation is retired"),
        ("--log-level=debug", "no typed runtime mapping"),
    ],
)
def test_legacy_flat_cli_retired_flags_fail_explicitly(
    tmp_path: Path, flag: str, message: str
) -> None:
    with pytest.raises(LegacyConfigError, match=message):
        parse_legacy_cli(
            ["dynamic", "--base-url", "http://localhost", "--model", "m",
             "--max-concurrency", "1", flag],
            base_dir=tmp_path,
        )


@pytest.mark.parametrize("source", ["flat-cli", "top-level-config"])
def test_main_accepts_legacy_invocation_without_requiring_new_subcommands(
    tmp_path: Path,
    monkeypatch,
    source: str,
) -> None:
    seen = []

    async def fake_run(config):
        seen.append(config)

    monkeypatch.setattr("perf_benchmark.cli.run_benchmark", fake_run)
    if source == "flat-cli":
        argv = [
            "dynamic",
            "--base-url",
            "http://127.0.0.1:8000",
            "--model",
            "m",
            "--dataset-path",
            str(tmp_path / "requests.jsonl"),
            "--max-concurrency",
            "2",
        ]
    else:
        path = tmp_path / "legacy.toml"
        path.write_text(toml.dumps(_legacy_config()), encoding="utf-8")
        argv = ["--config", str(path)]

    assert main(argv) == 0
    assert len(seen) == 1
    assert isinstance(seen[0].workload, FixedConcurrencyConfig)


def test_main_reports_package_version(capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.strip() == f"perf-benchmark {__version__}"


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        (
            {"dynamic_max_concurrency": float("inf")},
            "set dynamic_max_concurrency to a finite bound",
        ),
    ],
)
def test_unrepresentable_legacy_semantics_are_rejected_explicitly(
    tmp_path: Path,
    updates: dict,
    message: str,
) -> None:
    raw = deepcopy(_legacy_config())
    raw["dynamic_test"].update(updates)

    with pytest.raises(LegacyConfigError, match=message):
        LegacyConfigTranslator(tmp_path).translate(raw)


@pytest.mark.parametrize("dataset_type", ["synthetic", "multiturn-synthetic"])
def test_legacy_inline_synthetic_requires_the_bounded_manifest_format(
    tmp_path: Path, dataset_type: str
) -> None:
    raw = _legacy_config()
    mode = "multi-turn" if dataset_type == "multiturn-synthetic" else "dynamic"
    raw["benchmark"]["mode"] = mode
    raw["dataset"].update(
        dataset_path="",
        dataset_type=dataset_type,
        conversation_generation={"synthetic_multi_turn": True},
    )
    if mode == "multi-turn":
        raw["multi_turn_test"] = {"num_clients": 1}

    with pytest.raises(LegacyConfigError, match="synthetic-token manifest"):
        LegacyConfigTranslator(tmp_path).translate(raw)


def test_legacy_api_body_flags_are_preserved_in_extra_body(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["api"].update(
        disable_thinking=True,
        disable_ignore_eos=True,
        logprobs=3,
        best_of=2,
    )

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.target.extra_body == {
        "disable_thinking": True,
        "disable_ignore_eos": True,
        "logprobs": 3,
        "best_of": 2,
    }


def test_legacy_save_metadata_is_retained_and_redacted(tmp_path: Path) -> None:
    raw = _legacy_config()
    raw["save"].update(metadata={"case_id": "nightly", "owner": "perf"})

    config = LegacyConfigTranslator(tmp_path).translate(raw)

    assert config.metadata == {"case_id": "nightly", "owner": "perf"}
    assert config.redacted_dict()["metadata"] == {
        "case_id": "nightly",
        "owner": "perf",
    }
