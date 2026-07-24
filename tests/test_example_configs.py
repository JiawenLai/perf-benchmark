import json
import subprocess
from pathlib import Path

from perf_benchmark.config.loader import load_effective_config
from perf_benchmark.datasets.io.readers import HuggingFaceReader
from perf_benchmark.generation import integer_distribution


ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "docs/examples"


def test_examples_have_one_canonical_location() -> None:
    assert EXAMPLES.is_dir()
    assert not (ROOT / "examples").exists()


def test_all_checked_in_examples_are_valid_effective_configs() -> None:
    examples = sorted(EXAMPLES.rglob("*.toml"))
    assert len(examples) >= 50
    for path in examples:
        config = load_effective_config(path)
        assert config.target.base_url
        assert config.dataset.work_dir
        assert config.output.result_db


def test_examples_cover_every_supported_protocol_and_dataset_format() -> None:
    configs = [load_effective_config(path) for path in EXAMPLES.rglob("*.toml")]
    assert {config.target.protocol for config in configs} == {
        "openai-chat",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "mindie",
        "kts",
        "mistral-chat",
        "openai-multimodal",
        "openai-audio",
    }
    assert {config.dataset.format for config in configs} == {
        "jsonl",
        "json",
        "directory",
        "arrow",
        "huggingface",
        "synthetic-token",
        "csv",
        "xlsx",
        "parquet",
    }
    assert {config.dataset.adapter for config in configs} == {
        "openai-messages",
        "openai-completions",
        "openai-embeddings",
        "openai-rerank",
        "openai-audio",
        "alpaca",
        "openqa",
        "openai-conversation",
        "sharegpt-multi",
    }


def test_examples_cover_workload_and_scheduler_variants() -> None:
    configs = [load_effective_config(path) for path in EXAMPLES.rglob("*.toml")]
    assert {config.workload.kind for config in configs} == {
        "fixed-concurrency",
        "request-rate",
        "historical-replay",
        "fixed-active-sessions",
        "session-request-rate",
    }
    assert {
        config.workload.arrival for config in configs if hasattr(config.workload, "arrival")
    } == {"deterministic", "poisson", "gamma"}
    session_configs = [
        config
        for config in configs
        if config.workload.kind in {"fixed-active-sessions", "session-request-rate"}
    ]
    assert {config.workload.context.kind for config in session_configs} == {
        "recorded",
        "append-actual-output",
    }
    assert {
        config.workload.ready_dispatch
        for config in session_configs
        if hasattr(config.workload, "ready_dispatch")
    } == {
        "fifo",
        "round-robin",
        "random",
    }
    assert {
        config.workload.session_admission.kind
        for config in session_configs
        if hasattr(config.workload, "session_admission")
    } == {
        "weighted-ready-vs-new",
        "fixed-session-arrival-rate",
        "historical-session-arrival",
    }
    assert {config.workload.think_time.kind for config in session_configs} == {
        "zero",
        "fixed",
        "distribution",
        "recorded-completion-gap",
        "arrival-gap-approximation",
    }
    assert {
        config.workload.think_time.distribution
        for config in session_configs
        if config.workload.think_time.kind == "distribution"
    } == {"uniform", "exponential", "lognormal"}
    assert {config.workload.error_policy for config in session_configs} == {
        "end-session",
        "retry-turn",
        "skip-turn",
        "abort-trial",
    }


def test_examples_cover_sampling_sweep_storage_and_tokenizer_variants() -> None:
    configs = [load_effective_config(path) for path in EXAMPLES.rglob("*.toml")]
    assert {config.sampling.selector for config in configs} == {
        "all",
        "first",
        "historical-earliest",
        "random-without-replacement",
        "per-group-quota",
    }
    assert {config.sampling.orderer for config in configs} == {
        "preserve",
        "historical-start-time",
        "random",
    }
    assert {config.dataset.cache_policy for config in configs} == {"reuse", "run-scoped"}
    assert {config.dataset.tokenizer.kind for config in configs if config.dataset.tokenizer} == {
        "auto",
        "local",
    }
    assert {config.sweep.trial_data_policy for config in configs if config.sweep} == {
        "reuse",
        "disjoint",
    }
    assert {config.sweep.search_method for config in configs if config.sweep} == {
        "binary",
        "interpolated",
    }
    assert {
        "requests" if config.warmup.requests else "ratio" for config in configs if config.warmup
    } == {
        "requests",
        "ratio",
    }
    assert {config.quality.capacity_logic for config in configs} == {"all", "any"}
    assert {
        (config.output.save_local, config.output.remote_enabled, config.output.console)
        for config in configs
    } == {(True, False, True), (True, True, True), (False, True, False)}


def test_example_assets_and_legacy_commands_are_valid() -> None:
    for path in EXAMPLES.glob("assets/*.json"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(manifest, dict)
        if path.name.startswith("huggingface"):
            records = list(HuggingFaceReader(loader=lambda *args, **kwargs: ()).read(path))
            assert records == []
        elif "synthetic" in path.name:
            integer_distribution(manifest["input_tokens"], "input_tokens")
            integer_distribution(manifest["output_tokens"], "output_tokens")
            conversations = manifest.get("conversations")
            if conversations:
                integer_distribution(conversations["turns"], "turns")
                integer_distribution(
                    conversations["next_turn_added_tokens"], "next_turn_added_tokens"
                )
    for path in EXAMPLES.glob("07-legacy-cli-migrations/*.sh"):
        subprocess.run(["bash", "-n", str(path)], check=True)


def test_legacy_scenarios_keep_their_parameter_mappings() -> None:
    openqa = load_effective_config(
        EXAMPLES / "07-legacy-cli-migrations/openqa-question-answer.toml"
    )
    assert openqa.dataset.adapter == "openqa"
    assert openqa.dataset.fixed_output_tokens == 1024
    assert (openqa.workload.concurrency, openqa.sampling.count) == (1, 310)
    assert openqa.sweep is not None
    assert openqa.sweep.concurrencies == (1, 2, 4, 8, 16)
    assert openqa.sweep.units_per_trial == (10, 20, 40, 80, 160)
    assert openqa.sweep.trial_data_policy == "disjoint"
    assert openqa.metadata.engine == "vllm-ascend"
    assert openqa.target.extra_body["ignore_eos"] is False

    coding = load_effective_config(EXAMPLES / "07-legacy-cli-migrations/swe-bench-ai-coding.toml")
    assert (coding.dataset.format, coding.dataset.adapter) == ("directory", "openai-messages")
    assert coding.workload.kind == "fixed-active-sessions"
    assert coding.dataset.allow_user_key_fallback is True
    assert coding.dataset.idle_gap_seconds is None
    assert (coding.sampling.selector, coding.sampling.orderer) == (
        "all",
        "historical-start-time",
    )
    assert coding.workload.kind == "fixed-active-sessions"
    assert (coding.workload.active_sessions, coding.workload.max_in_flight_requests) == (12, 12)
    assert (coding.workload.think_time.kind, coding.workload.context.kind) == (
        "zero",
        "recorded",
    )
    assert coding.workload.duration_s == 1200
    assert coding.metadata.engine == "sllm"
