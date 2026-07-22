from __future__ import annotations

import argparse
import json
import math
from collections.abc import Sequence
from pathlib import Path

from perf_benchmark.config.legacy_synthetic import add_cli_arguments
from perf_benchmark.config.legacy_synthetic import collect_cli_options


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
    add_cli_arguments(parser)
    parser.add_argument("--result-dir", default="results")
    parser.add_argument("--result-filename", default="model_performance")


def _add_dynamic_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dynamic-max-concurrency",
        "--max-concurrency",
        "--parallel",
        dest="dynamic_max_concurrency",
        nargs="+",
        type=float,
        default=[math.inf],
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


def _warmup_value(value: str) -> int | float:
    number = float(value)
    return int(number) if number.is_integer() else number


def parse_legacy_cli(argv: Sequence[str], *, base_dir: str | Path = "."):
    from perf_benchmark.config.legacy import (
        LegacyConfigError,
        LegacyConfigTranslator,
        _API_FIELDS,
        _BENCHMARK_FIELDS,
        _DATASET_FIELDS,
        _DYNAMIC_FIELDS,
        _IGNORED_LEGACY_FIELDS,
        _MULTI_FIELDS,
        _RETIRED_FIELDS,
        _SAVE_FIELDS,
        _STATS_FIELDS,
        _STOP_FIELDS,
        _parse_metadata,
        _take,
    )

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
    synthetic_options = collect_cli_options(args)
    synthetic_multi = bool(args.pop("synthetic_multi_turn", False))
    conversation = synthetic_options.setdefault("conversation_generation", {})
    for name in ("num_conversations", "text_files"):
        if (value := args.pop(name, None)) not in (None, []):
            conversation[name] = value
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
    if synthetic_multi:
        args["dataset_type"] = "multiturn-synthetic"
        conversation["synthetic_multi_turn"] = True
    metadata = _parse_metadata(args.pop("metadata"))
    maximum_conversations = args.pop("max_num_conversations", None)
    if maximum_conversations is not None and args.get("num_prompts") is None:
        args["num_prompts"] = [maximum_conversations]
    raw = {
        "api": _take(args, _API_FIELDS),
        "benchmark": {"mode": mode, **_take(args, _BENCHMARK_FIELDS)},
        "dataset": {**_take(args, _DATASET_FIELDS), **synthetic_options},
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
