from __future__ import annotations

import argparse
import json
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from perf_benchmark.config.models import EffectiveConfig


class LegacyConfigError(ValueError):
    pass
class LegacyConfigTranslator:
    def __init__(self, base_dir: str | Path = ".") -> None:
        self.base_dir = Path(base_dir).resolve()

    def translate(self, old: Mapping[str, Any]) -> EffectiveConfig:
        api = _section(old, "api")
        benchmark = _section(old, "benchmark")
        dataset = _section(old, "dataset")
        dynamic = _section(old, "dynamic_test")
        save = _section(old, "save")
        seed = int(benchmark.get("seed", 2024))
        result_dir = self._path(save.get("result_dir", "results"))
        mode = str(benchmark.get("mode", "dynamic"))
        sampling, length_pairs = self._sampling(dataset, dynamic, seed)
        quality = _quality(
            _section(old, "stats"), _section(old, "stop_strategy")
        )
        workload, sweep = self._workload(
            mode, dynamic, old, sampling, seed, length_pairs, quality
        )
        translated = {
            "run_id": None,
            "metadata": _metadata(save),
            "target": _target(api),
            "dataset": self._dataset(dataset, dynamic, mode, result_dir),
            "sampling": sampling,
            "workload": workload,
            "sweep": sweep,
            "warmup": _warmup(benchmark, dynamic),
            "quality": quality,
            "output": {
                "result_db": result_dir / _result_name(save),
                "console": not bool(benchmark.get("disable_pbar", False)),
            },
        }
        return EffectiveConfig.model_validate(translated)

    def _dataset(
        self,
        dataset: Mapping[str, Any],
        dynamic: Mapping[str, Any],
        mode: str,
        result_dir: Path,
    ) -> dict[str, Any]:
        path = self._path(dataset.get("dataset_path", ""))
        adapter, recipe = _dataset_adapter(
            str(dataset.get("dataset_type", "openai-messages")), mode
        )
        if dataset.get("enable_shared_prefix") and recipe != "loogle":
            raise LegacyConfigError(
                "legacy shared-prefix generation is retired; use a synthetic-token "
                "manifest or the typed loogle conversation recipe"
            )
        translated: dict[str, Any] = {
            "path": path,
            "format": _dataset_format(path),
            "adapter": adapter,
            "builder": "conversation" if mode == "multi-turn" else "independent",
            "work_dir": result_dir / "workload-cache",
            "fixed_output_tokens": dynamic.get("dynamic_fixed_output_len"),
            "shared_prefix": bool(dataset.get("enable_shared_prefix", False)),
        }
        if dynamic.get("per_user_replay"):
            translated.update(
                builder="conversation",
                allow_user_key_fallback=True,
                idle_gap_seconds=1e100,
            )
        if recipe is not None:
            translated["recipe"] = recipe
            tokenizer = dataset.get("tokenizer_path")
            if tokenizer:
                translated["tokenizer"] = {
                    "kind": "huggingface",
                    "model": str(self._path(tokenizer)),
                }
        return translated

    def _sampling(self, dataset: Mapping[str, Any], dynamic: Mapping[str, Any], seed: int) -> tuple[dict[str, Any], tuple[tuple[int, int], ...]]:
        counts = _positive_ints(dataset.get("num_prompts"), "num_prompts")
        sampling: dict[str, Any] = {
            "selector": "first" if counts else "all",
            "orderer": "random" if dataset.get("shuffle") else "preserve",
        }
        if counts:
            sampling["count"] = counts[0]
        if dataset.get("shuffle"):
            sampling["seed"] = seed
        input_lengths = _positive_ints(dynamic.get("input_len"), "input_len")
        output_lengths = _positive_ints(dynamic.get("output_len"), "output_len")
        if bool(input_lengths) != bool(output_lengths) or len(input_lengths) != len(output_lengths):
            raise LegacyConfigError("--input-len and --output-len must have equal non-empty lengths")
        pairs = tuple(zip(input_lengths, output_lengths))
        if input_lengths:
            sampling.update(
                input_tokens_min=input_lengths[0], input_tokens_max=input_lengths[0],
                output_tokens_min=output_lengths[0], output_tokens_max=output_lengths[0],
            )
        return sampling, pairs

    def _workload(self, mode, dynamic, old, sampling, seed, length_pairs=(), quality=None):
        if mode == "multi-turn":
            return self._multi_turn(
                dynamic, _section(old, "multi_turn_test"), seed
            ), None
        if mode != "dynamic":
            raise LegacyConfigError(f"unsupported legacy benchmark mode: {mode!r}")
        concurrencies = _concurrencies(dynamic.get("dynamic_max_concurrency", math.inf))
        if dynamic.get("per_user_replay"):
            think_time = (
                {"kind": "arrival-gap-approximation"}
                if dynamic.get("use_time_replay")
                else {"kind": "zero"}
            )
            return {
                "kind": "fixed-active-sessions",
                "active_sessions": concurrencies[0],
                "max_in_flight_requests": concurrencies[0],
                "think_time": think_time,
                "context": {"kind": "recorded"},
                "duration_s": dynamic.get("max_duration"),
            }, None
        common = {"max_in_flight_requests": concurrencies[0]}
        if dynamic.get("use_time_replay"):
            workload = {"kind": "historical-replay", **common}
        elif math.isfinite(float(dynamic.get("request_rate", math.inf))):
            workload = {
                "kind": "request-rate",
                "request_rate": dynamic["request_rate"],
                "arrival": "gamma",
                "burstiness": dynamic.get("burstiness", 1.0),
                "seed": _section(old, "benchmark").get("seed", 2024),
                "duration_s": dynamic.get("max_duration"),
                **common,
            }
        else:
            cycle = bool(dynamic.get("cycle"))
            workload = {
                "kind": "fixed-concurrency",
                "concurrency": concurrencies[0],
                "duration_s": (
                    dynamic.get("cycle_duration", 7 * 24 * 3600)
                    if cycle
                    else dynamic.get("max_duration")
                ),
                "on_exhaustion": "cycle" if cycle else "stop",
            }
        if len(concurrencies) == 1 and not length_pairs:
            return workload, None
        if workload["kind"] != "fixed-concurrency":
            raise LegacyConfigError("legacy concurrency sweeps require closed-loop mode")
        if "count" not in sampling:
            raise LegacyConfigError("legacy concurrency sweeps require num_prompts")
        return workload, {
            "concurrencies": concurrencies,
            "trial_data_policy": "reuse",
            "units_per_trial": sampling["count"],
            "length_pairs": length_pairs or (),
            **(
                _legacy_tuning(old, quality or {})
                if len(concurrencies) > 1 and not length_pairs
                else {}
            ),
        }

    def _multi_turn(self, dynamic, multi, seed):
        if multi.get("disable_wait_client_send_all"):
            raise LegacyConfigError("disable_wait_client_send_all changes completion semantics")
        if multi.get("no_early_stop") is False:
            raise LegacyConfigError("legacy multi-turn early stop has no lossless mapping")
        if multi.get("warmup_step"):
            raise LegacyConfigError("legacy warmup_step requires an explicit migration")
        clients = int(multi.get("num_clients", 1))
        active = int(multi.get("max_active_conversations") or clients)
        if clients <= 0 or active < clients:
            raise LegacyConfigError("max_active_conversations must cover every client")
        max_turns = multi.get("max_turns")
        skip = bool(multi.get("skip_first_turn"))
        request_turns = None
        if max_turns is not None:
            max_turns = int(max_turns)
            if max_turns <= 0 or max_turns % 2:
                raise LegacyConfigError("legacy max_turns must be a positive even message count")
            request_turns = max_turns // 2 - int(skip)
            if request_turns <= 0:
                raise LegacyConfigError("legacy turn window sends no measured requests")
        sampling = str(multi.get("conversation_sampling", "random")).replace("_", "-")
        return {
            "kind": "legacy-client-lanes",
            "clients": clients,
            "per_client_request_rate": dynamic.get("request_rate", math.inf),
            "max_active_sessions_per_client": active // clients,
            "conversation_sampling": sampling,
            "seed": seed,
            "context": {"kind": "append-actual-output"},
            "skip_first_turn": skip,
            "max_request_turns": request_turns,
        }

    def _path(self, value: Any) -> Path:
        path = Path(str(value))
        return path if path.is_absolute() else self.base_dir / path

def parse_legacy_cli(
    argv: Sequence[str], *, base_dir: str | Path = "."
) -> EffectiveConfig:
    parser = argparse.ArgumentParser(prog="perf-benchmark")
    subparsers = parser.add_subparsers(dest="mode", required=True)
    for mode in ("dynamic", "multi-turn"):
        child = subparsers.add_parser(mode)
        _add_common_arguments(child)
        _add_dynamic_arguments(child)
        if mode == "multi-turn":
            _add_multi_turn_arguments(child)
    args = vars(parser.parse_args(argv))
    mode = args.pop("mode")
    if args.pop("profile"):
        raise LegacyConfigError("legacy server profiling is retired from the benchmark client")
    if args.pop("disable_save_result"):
        raise LegacyConfigError("the canonical local SQLite result store cannot be disabled")
    if args.pop("disable_warm"):
        args["warmup_num"] = None
    retired = {}
    for name in _RETIRED_FIELDS:
        value = args.pop(name, None)
        if value not in (None, False):
            retired[name] = value
    if retired:
        flags = ", ".join("--" + name.replace("_", "-") for name in sorted(retired))
        raise LegacyConfigError(
            f"legacy options {flags} have no typed runtime mapping; use the stats "
            "subcommand or an explicit bounded dataset manifest"
        )
    for name in _IGNORED_LEGACY_FIELDS:
        args.pop(name, None)
    if args.pop("synthetic"):
        args["dataset_type"] = "synthetic"
    metadata = _parse_metadata(args.pop("metadata"))
    maximum_conversations = args.pop("max_num_conversations", None)
    if maximum_conversations is not None and args.get("num_prompts") is None:
        args["num_prompts"] = [maximum_conversations]
    raw = {
        "api": _take(args, _API_FIELDS),
        "benchmark": {"mode": mode, **_take(args, _BENCHMARK_FIELDS)},
        "dataset": _take(args, _DATASET_FIELDS),
        "dynamic_test": _take(args, _DYNAMIC_FIELDS),
        "stats": _take(args, _STATS_FIELDS),
        "stop_strategy": _take(args, _STOP_FIELDS),
        "save": {**_take(args, _SAVE_FIELDS), "metadata": metadata},
    }
    if mode == "multi-turn":
        raw["multi_turn_test"] = _take(args, _MULTI_FIELDS)
    if args:
        names = ", ".join(sorted(args))
        raise LegacyConfigError(f"legacy parser fields have no translation: {names}")
    return LegacyConfigTranslator(base_dir).translate(raw)

def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-url", "--url", required=True)
    parser.add_argument("--endpoint", default="/v1/chat/completions")
    parser.add_argument("--api-key", "--apikey", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--response-mode", "--api", default="openai-chat")
    parser.add_argument("--disable-stream", action="store_true")
    parser.add_argument("--time-out", type=float, default=6 * 60 * 60)
    parser.add_argument("--extra-body", type=json.loads, default={})
    parser.add_argument("--extra-headers", type=json.loads, default={})
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--disable-ignore-eos", action="store_true")
    parser.add_argument("--logprobs", type=int, default=0)
    parser.add_argument("--best-of", type=int, default=1)
    parser.add_argument("--dataset-path", default="filtered.json")
    parser.add_argument("--dataset-type", "--dataset", default="openai-messages")
    parser.add_argument("--tokenizer-path")
    parser.add_argument("--shuffle", action="store_true")
    parser.add_argument("--num-prompts", nargs="+", type=int)
    parser.add_argument("--enable-shared-prefix", action="store_true")
    parser.add_argument("--seed", type=int, default=2024)
    parser.add_argument("--warmup-num", type=_warmup_value)
    parser.add_argument("--disable-pbar", action="store_true")
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--goodput", nargs="+", default=["ttft:<=5000", "throughput:>=10"])
    parser.add_argument("--disable-acc", action="store_true")
    parser.add_argument("--metadata", nargs="*", default=[])
    parser.add_argument("--disable-save-result", action="store_true")
    parser.add_argument("--disable-warm", action="store_true")
    parser.add_argument("--disable-export-to-excel", action="store_true")
    parser.add_argument("--disable-push-to-mysql", action="store_true")
    parser.add_argument("--encoding")
    parser.add_argument("--sheet-name")
    parser.add_argument("--export-col", nargs="+")
    parser.add_argument("--print-stats", action="store_true")
    parser.add_argument("--text-files", nargs="+")
    parser.add_argument("--log-level")
    for flag in sorted(_RETIRED_SYNTHETIC_FLAGS):
        parser.add_argument("--" + flag.replace("_", "-"))
    parser.add_argument("--result-dir", default="results")
    parser.add_argument("--result-filename", default="model_performance")

def _add_dynamic_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dynamic-max-concurrency", "--max-concurrency", "--parallel",
        dest="dynamic_max_concurrency", nargs="+", type=float, default=[math.inf]
    )
    parser.add_argument("--request-rate", "-rr", type=float, default=math.inf)
    parser.add_argument("--burstiness", type=float, default=1.0)
    parser.add_argument("--use-time-replay", action="store_true")
    parser.add_argument("--per-user-replay", action="store_true")
    parser.add_argument("--max-duration", type=float)
    parser.add_argument("--cycle", action="store_true")
    parser.add_argument("--cycle-duration", type=float, default=7 * 24 * 3600)
    parser.add_argument("--dynamic-fixed-output-len", "--max-tokens", type=int)
    parser.add_argument("--input-len", nargs="+", type=int)
    parser.add_argument("--output-len", nargs="+", type=int)
    parser.add_argument("--stop-slo", nargs="*", default=["ttft:10000", "throughput:7"])
    parser.add_argument("--stop-strategy", choices=("slo", "acc", "all"), default="all")
    parser.add_argument("--slo-logic", choices=("or", "and"), default="or")
    parser.add_argument("--synthetic", action="store_true")

def _add_multi_turn_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--num-clients", type=int, default=1)
    parser.add_argument("--max-active-conversations", type=int)
    parser.add_argument("--conversation-sampling", default="random")
    parser.add_argument("--skip-first-turn", action="store_true")
    parser.add_argument("--max-turns", type=int)
    parser.add_argument("--max-num-conversations", type=int)
    parser.add_argument("--num-conversations", type=int)
    parser.add_argument("--warmup-percentages")
    parser.add_argument("--synthetic-multi-turn", action="store_true")
    parser.add_argument("--disable-wait-client-send-all", action="store_true")
    parser.add_argument("--enable-early-stop", dest="no_early_stop", action="store_false")
    parser.add_argument("--warmup-step", action="store_true")

_API_FIELDS = {"base_url", "endpoint", "api_key", "model", "response_mode", "disable_stream", "time_out", "extra_body", "extra_headers", "disable_thinking", "disable_ignore_eos", "logprobs", "best_of"}
_DATASET_FIELDS = {"dataset_path", "dataset_type", "tokenizer_path", "shuffle", "num_prompts", "enable_shared_prefix"}
_DYNAMIC_FIELDS = {"dynamic_max_concurrency", "request_rate", "burstiness", "use_time_replay", "per_user_replay", "max_duration", "cycle", "cycle_duration", "dynamic_fixed_output_len", "input_len", "output_len"}
_SAVE_FIELDS = {"result_dir", "result_filename"}
_BENCHMARK_FIELDS = {"seed", "warmup_num", "disable_pbar"}
_STATS_FIELDS = {"goodput", "disable_acc"}
_STOP_FIELDS = {"stop_slo", "stop_strategy", "slo_logic"}
_RETIRED_SYNTHETIC_FLAGS = {
    "common_prefix_num_tokens_distribution", "num_tokens_distribution",
    "num_turns_distribution", "output_num_tokens_distribution",
    "prefix_num_tokens_distribution", "synthetic_base_dataset_path",
    "synthetic_base_dataset_type", "synthetic_input_len",
    "synthetic_max_image_resolution", "synthetic_mean", "synthetic_output_len",
    "synthetic_prefix_len", "synthetic_prefix_num", "synthetic_prompt_num",
    "synthetic_range_ratio", "synthetic_sample_dist", "synthetic_stddev",
}
_RETIRED_FIELDS = _RETIRED_SYNTHETIC_FLAGS | {
    "encoding", "export_col", "num_conversations", "print_stats", "sheet_name",
    "synthetic_multi_turn", "text_files", "warmup_percentages", "log_level",
}
_IGNORED_LEGACY_FIELDS = {
    "disable_export_to_excel", "disable_push_to_mysql",
}
_MULTI_FIELDS = {"num_clients", "max_active_conversations", "conversation_sampling", "skip_first_turn", "max_turns", "disable_wait_client_send_all", "no_early_stop", "warmup_step"}

def _take(source: dict[str, Any], fields: set[str]) -> dict[str, Any]:
    return {key: source.pop(key) for key in fields if key in source}


def _warmup_value(value: str) -> int | float:
    number = float(value)
    return int(number) if number.is_integer() else number


def _parse_metadata(items: Sequence[str]) -> dict[str, str]:
    result = {}
    for item in items:
        if "=" not in item:
            raise LegacyConfigError(f"metadata must use KEY=VALUE: {item!r}")
        key, value = item.split("=", 1)
        if not key:
            raise LegacyConfigError("metadata key must not be empty")
        result[key] = value
    return result


def _section(value: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    section = value.get(key, {})
    if not isinstance(section, Mapping):
        raise LegacyConfigError(f"legacy section {key!r} must be a table")
    return section


def _target(api: Mapping[str, Any]) -> dict[str, Any]:
    if not api.get("model"):
        raise LegacyConfigError(
            "automatic model discovery is retired; set api.model explicitly"
        )
    if not api.get("response_mode"):
        raise LegacyConfigError(
            "automatic protocol discovery is retired; set api.response_mode explicitly"
        )
    protocol = str(api["response_mode"])
    stream = not bool(api.get("disable_stream", False))
    if protocol in {"openai-embeddings", "openai-rerank"}:
        stream = False
    extra_body = dict(api.get("extra_body") or {})
    for key in ("disable_thinking", "disable_ignore_eos", "logprobs", "best_of"):
        if key in api:
            extra_body.setdefault(key, api[key])
    return {
        "base_url": api.get("base_url"),
        "endpoint": api.get("endpoint", "/v1/chat/completions"),
        "api_key": api.get("api_key", ""),
        "model": api.get("model", ""),
        "protocol": protocol,
        "stream": stream,
        "timeout_s": api.get("time_out", 6 * 60 * 60),
        "extra_body": extra_body,
        "extra_headers": api.get("extra_headers") or {},
    }


def _dataset_adapter(dataset_type: str, mode: str) -> tuple[str, str | None]:
    if dataset_type in {"synthetic", "multiturn-synthetic"}:
        raise LegacyConfigError(
            "legacy inline synthetic config is retired; use a bounded "
            "synthetic-token manifest"
        )
    if dataset_type in {"shakespeare", "random-rerank", "random-audio", "random-mm"}:
        raise LegacyConfigError(
            f"legacy implicit dataset {dataset_type!r} is retired; provide an explicit "
            "bounded dataset or synthetic-token manifest"
        )
    direct = {"openai-messages", "openai-completions", "openai-embeddings", "openai-rerank", "openai-audio", "costrict", "time-replay"}
    if dataset_type == "chatrag-per-turn":
        return "openai-messages", None
    recipes = {
        "sharegpt": "sharegpt-single", "longbench": "longbench_v1",
        "longbench-v1": "longbench_v1", "multiturn-sharegpt": "sharegpt-multi",
        "sharegpt-multi": "sharegpt-multi", "mt-bench": "mt-bench", "loogle": "loogle",
        "multiturn-loogle": "loogle", "chatrag-multiturn": "openai-conversation",
    }
    if dataset_type in direct:
        return dataset_type, None
    recipe = recipes.get(dataset_type, dataset_type)
    if mode == "multi-turn":
        if recipe not in {"sharegpt-multi", "mt-bench", "loogle", "openai-conversation"}:
            raise LegacyConfigError(f"unsupported legacy multi-turn dataset: {dataset_type!r}")
        return "conversation-recipe", recipe
    return "mapped-chat", recipe


def _dataset_format(path: Path) -> str:
    if path.is_dir() or not path.suffix:
        return "directory"
    return {
        ".jsonl": "jsonl", ".json": "json-array", ".csv": "csv",
        ".xlsx": "xlsx", ".parquet": "parquet", ".arrow": "arrow",
    }.get(path.suffix.lower(), "jsonl")


def _positive_ints(value: Any, field: str) -> tuple[int, ...]:
    if value is None:
        return ()
    values = value if isinstance(value, (list, tuple)) else (value,)
    result = tuple(int(item) for item in values)
    if any(item <= 0 for item in result):
        raise LegacyConfigError(f"{field} must contain positive integers")
    return result


def _concurrencies(value: Any) -> tuple[int, ...]:
    values = value if isinstance(value, (list, tuple)) else (value,)
    if not values or any(not math.isfinite(float(item)) for item in values):
        raise LegacyConfigError(
            "unbounded in-flight mode is retired; set dynamic_max_concurrency "
            "to a finite bound"
        )
    if any(float(item) <= 0 or not float(item).is_integer() for item in values):
        raise LegacyConfigError("legacy concurrency values must be positive integers")
    return tuple(int(item) for item in values)


def _quality(
    stats: Mapping[str, Any], stop: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    aliases = {"ttft": "ttft_ms", "tpot": "tpot_ms", "e2el": "e2e_ms", "throughput": "decode_throughput"}
    criteria = []
    for expression in stats.get("goodput") or ():
        match = re.fullmatch(r"([^:]+):\s*(<=|>=|<|>)?\s*([0-9.]+)", str(expression))
        if match is None or match.group(1) not in aliases | _TRIAL_METRICS.keys():
            raise LegacyConfigError(f"unsupported legacy goodput criterion: {expression!r}")
        name, operator, threshold = match.groups()
        if name not in aliases:
            continue
        criteria.append({
            "metric": aliases[name],
            "operator": operator or (">=" if name == "throughput" else "<="),
            "threshold": float(threshold),
        })
    stop = stop or {}
    stop_criteria = _trial_criteria(
        stop.get("stop_slo") or ("ttft:10000", "throughput:7"), stop=True
    )
    acc_criteria = _trial_criteria(stats.get("goodput") or (), stop=False)
    old_logic = str(stop.get("slo_logic", "or"))
    return {
        "goodput": criteria,
        "sla": stop_criteria,
        "acc": acc_criteria,
        "sla_logic": "all" if old_logic == "or" else "any",
    }


_TRIAL_METRICS = {
    "ttft": "ttft_mean", "throughput": "decode_throughput_mean",
    "tpot": "tpot_mean", "e2el": "e2e_mean",
    "mean_TTFT": "ttft_mean", "median_TTFT": "ttft_p50",
    "P90_TTFT": "ttft_p90", "P95_TTFT": "ttft_p95", "P99_TTFT": "ttft_p99",
    "mean_TPOT": "tpot_mean", "median_TPOT": "tpot_p50",
    "P90_TPOT": "tpot_p90", "P95_TPOT": "tpot_p95", "P99_TPOT": "tpot_p99",
    "mean_E2EL": "e2e_mean", "median_E2EL": "e2e_p50",
    "P90_E2EL": "e2e_p90", "P95_E2EL": "e2e_p95", "P99_E2EL": "e2e_p99",
    "mean_decode_throughput": "decode_throughput_mean",
    "P90_decode_throughput": "decode_throughput_p90",
    "P95_decode_throughput": "decode_throughput_p95",
    "P99_decode_throughput": "decode_throughput_p99",
}


def _trial_criteria(expressions, *, stop: bool) -> list[dict[str, Any]]:
    defaults = {"ttft": ">=", "throughput": "<=", "tpot": ">=", "e2el": ">="}
    healthy_defaults = {"ttft": "<=", "throughput": ">=", "tpot": "<=", "e2el": "<="}
    inverse = {"<=": ">", ">=": "<", "<": ">=", ">": "<="}
    result = []
    for expression in expressions:
        match = re.fullmatch(r"([^:]+):\s*(<=|>=|<|>)?\s*([0-9.]+)", str(expression))
        if match is None or match.group(1) not in _TRIAL_METRICS:
            raise LegacyConfigError(f"unsupported legacy trial criterion: {expression!r}")
        name, operator, threshold = match.groups()
        operator = operator or (defaults if stop else healthy_defaults).get(name, "<=")
        result.append({
            "metric": _TRIAL_METRICS[name],
            "operator": inverse[operator] if stop else operator,
            "threshold": float(threshold),
        })
    return result


def _legacy_tuning(old: Mapping[str, Any], quality: Mapping[str, Any]) -> dict[str, Any]:
    stop = _section(old, "stop_strategy")
    strategy = str(stop.get("stop_strategy", "slo"))
    if strategy == "all":
        return {}
    if strategy not in {"slo", "acc"}:
        raise LegacyConfigError(f"unsupported legacy stop strategy: {strategy!r}")
    stats = _section(old, "stats")
    accuracy = strategy == "acc" or (
        bool(quality.get("acc")) and not bool(stats.get("disable_acc", False))
    )
    return {"auto_tune": True, "stop_strategy": "acc" if accuracy else "sla"}


def _warmup(benchmark: Mapping[str, Any], dynamic: Mapping[str, Any]) -> dict[str, Any] | None:
    value = benchmark.get("warmup_num")
    if value is None or value == 0:
        return None
    concurrency = _concurrencies(dynamic.get("dynamic_max_concurrency", 1))[0]
    if isinstance(value, float) and 0 < value <= 1:
        if dynamic.get("per_user_replay"):
            raise LegacyConfigError(
                "per-user ratio warmup has no lossless typed mapping; split each "
                "user trace before running or use warmup_first_turn"
            )
        return {"ratio": value, "concurrency": concurrency, "data_source": "trial-prefix"}
    requests = int(value)
    if requests <= 0:
        return None
    return {"requests": requests, "concurrency": concurrency, "data_source": "trial-prefix"}


def _result_name(save: Mapping[str, Any]) -> str:
    name = str(save.get("result_filename", "model_performance"))
    return name if name.endswith(".db") else f"{name}.db"


def _metadata(save: Mapping[str, Any]) -> dict[str, Any]:
    value = save.get("metadata") or {}
    if not isinstance(value, Mapping):
        raise LegacyConfigError("legacy save.metadata must be a table")
    return dict(value)
