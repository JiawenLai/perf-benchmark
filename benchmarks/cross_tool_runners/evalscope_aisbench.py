"""Run the unmodified EvalScope and AISBench serving benchmark implementations.

Each invocation runs one comparator, with a fixed local prompt fixture and no
warmup. The caller owns the mock server, run identity, and sequential scheduling.
This adapter never computes benchmark metrics: native reports remain the source.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
import subprocess
import sqlite3
import struct
import sys
import types
from typing import Any, Mapping


if __package__:
    from .aisbench_tables import read_native_tables
else:  # Also invoked as a standalone script in the native tooling environments.
    from aisbench_tables import read_native_tables

PROMPT = "A " * 32
FORMAL_ENV_ARM = "PERF_BENCHMARK_AISBENCH_FORMAL"
FORMAL_ENV_CARD = "PERF_BENCHMARK_AISBENCH_FORMAL_CARD"
FORMAL_ENV_CLEAR = "PERF_BENCHMARK_AISBENCH_CLEAR"
FORMAL_CARD = "W3-5"
FORMAL_CLEAR = "aisbench_stall_waitpoint_live"


def _json_default(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if hasattr(value, "tolist"):
        return value.tolist()
    raise TypeError(f"Cannot serialize native result {type(value).__name__}")


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, default=_json_default) + "\n",
        encoding="utf-8",
    )


def _evalscope_serving_import(root: Path) -> None:
    """Load actual serving modules without importing unrelated accuracy plugins.

    EvalScope's root __init__ eagerly registers every accuracy benchmark,
    evaluator and model. The official perf entrypoint does not need those
    registrations. A namespace points to the unchanged checkout; all perf,
    dataset, HTTP, persistence and metric code is imported from that checkout.
    """
    # The supplied checkout also has a pre-existing deletion of trie.py, which
    # its all-dataset __init__ imports. Register only the selected official
    # plugins; preserve that checkout state and leave their code untouched.
    for name in (
        "evalscope", "evalscope.perf.plugin", "evalscope.perf.plugin.api",
        "evalscope.perf.plugin.datasets",
    ):
        directory = root.joinpath(*name.split("."))
        package = types.ModuleType(name)
        package.__path__ = [str(directory)]
        package.__file__ = str(directory / "__init__.py")
        package.__spec__ = importlib.util.spec_from_loader(
            name, loader=None, is_package=True
        )
        sys.modules[name] = package
    registry = importlib.import_module("evalscope.perf.plugin.registry")
    plugin = sys.modules["evalscope.perf.plugin"]
    plugin.ApiRegistry = registry.ApiRegistry
    plugin.DatasetRegistry = registry.DatasetRegistry
    importlib.import_module("evalscope.perf.plugin.api.openai_api")
    importlib.import_module("evalscope.perf.plugin.datasets.line_by_line")


def run_evalscope(args: argparse.Namespace) -> dict[str, Any]:
    _evalscope_serving_import(args.root)
    from evalscope.perf.main import run_perf_benchmark

    fixture = args.output / "requests.jsonl"
    request = {
        "model": args.model,
        "max_tokens": args.completion_tokens,
        "temperature": 0,
        "stream": args.stream,
    }
    if args.stream:
        request["stream_options"] = {"include_usage": True}
    if args.reasoning_effort is not None:
        request["reasoning_effort"] = args.reasoning_effort
    if args.disable_thinking:
        request["chat_template_kwargs"] = {"enable_thinking": False}
    fixture.write_text(
        "".join(
            json.dumps(request | {"messages": [{"role": "user", "content": prompt}]}) + "\n"
            for prompt in args.prompts
        ),
        encoding="utf-8",
    )
    config = {
        "url": args.base_url.rstrip("/") + "/chat/completions",
        "model": args.model,
        "api": "openai",
        "api_key": "mock-key",
        "dataset": "line_by_line",
        "dataset_path": str(fixture),
        "tokenizer_path": str(args.tokenizer),
        "number": args.count,
        "parallel": args.concurrency,
        "stream": args.stream,
        "max_tokens": args.completion_tokens,
        "warmup_num": 0,
        "no_test_connection": True,
        "no_timestamp": True,
        "num_workers": 1,
        "seed": None,
        "outputs_dir": str(args.output / "native"),
        "debug": False,
    }
    _write_json(args.output / "config.json", config)
    _write_json(args.output / "command.json", {
        "argv": [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
        "entrypoint": "evalscope.perf.main.run_perf_benchmark(config)",
        "config": str(args.output / "config.json"),
    })
    result = run_perf_benchmark(config)
    _write_json(args.output / "native_result.json", result)
    return {
        "entrypoint": "evalscope.perf.main.run_perf_benchmark(config)",
        "import_scope": "official serving modules plus OpenAI and line_by_line plugins; unrelated accuracy and dataset registrations omitted",
        "native_result": str(args.output / "native_result.json"),
        "native_metrics": result,
    }


def _aisbench_config(args: argparse.Namespace, fixture: Path) -> str:
    if not args.base_url.rstrip("/").endswith("/v1"):
        raise ValueError("AISBench adapter expects a base URL ending in /v1")
    service_root = args.base_url.rstrip("/")[:-3] + "/"
    generation_parameters: dict[str, Any] = {"temperature": 0}
    if args.reasoning_effort is not None:
        generation_parameters["reasoning_effort"] = args.reasoning_effort
    if args.disable_thinking:
        generation_parameters["chat_template_kwargs"] = {"enable_thinking": False}
    return f'''from ais_bench.benchmark.models.api_models.vllm_custom_api_chat import VLLMCustomAPIChat
from ais_bench.benchmark.datasets.custom import CustomDataset
from ais_bench.benchmark.openicl.icl_prompt_template import PromptTemplate
from ais_bench.benchmark.openicl.icl_retriever import ZeroRetriever
from ais_bench.benchmark.openicl.icl_inferencer import GenInferencer
from ais_bench.benchmark.summarizers import DefaultPerfSummarizer
from ais_bench.benchmark.calculators import DefaultPerfMetricCalculator

models = [dict(
    attr="service", type=VLLMCustomAPIChat, abbr="mock-chat",
    path={str(args.tokenizer)!r}, model={args.model!r}, stream={args.stream!r},
    url={service_root!r}, max_out_len={args.completion_tokens}, batch_size={args.concurrency},
    request_rate=0, use_timestamp=False, retry=1, trust_remote_code=False,
    generation_kwargs={generation_parameters!r},
)]
datasets = [dict(
    abbr="fixed-prompt", type=CustomDataset, path={str(fixture)!r}, meta_path="",
    reader_cfg=dict(input_columns=["question", "max_out_len"], output_column="answer"),
    infer_cfg=dict(
        prompt_template=dict(type=PromptTemplate, template="{{question}}"),
        retriever=dict(type=ZeroRetriever), inferencer=dict(type=GenInferencer),
    ),
)]
summarizer = dict(
    attr="performance", type=DefaultPerfSummarizer,
    calculator=dict(type=DefaultPerfMetricCalculator,
                    stats_list=["Average", "Min", "Max", "Median", "P75", "P90", "P99"]),
)
work_dir = {str(args.output / "native")!r}
'''


def _initialize_aisbench_progress_ipc():
    """Original AISBench initializer with the logical message extent sliced.

    macOS allocates a SharedMemory page (16384 bytes) for the requested 24-byte
    progress message. The original whole-buffer assignment fails because the
    packed message is 24 bytes. Its unchanged readers already slice this extent.
    """
    from multiprocessing import shared_memory
    from ais_bench.benchmark.utils.config.message_constants import FMT, MESSAGE_SIZE

    shm = shared_memory.SharedMemory(create=True, size=MESSAGE_SIZE)
    shm.buf[:MESSAGE_SIZE] = struct.pack(FMT, 0, 0, 0, 0, 0, 0)
    return shm


def install_aisbench_platform() -> None:
    """Select the process start method and adapt only private progress IPC.

    A scoped sitecustomize invokes this in the CLI and native task subprocesses.
    """
    import multiprocessing

    start_method = multiprocessing.get_start_method(allow_none=True)
    if start_method is None:
        multiprocessing.set_start_method("fork")
    elif start_method != "fork":
        raise RuntimeError(f"AISBench harness expected fork before imports, got {start_method}")
    from ais_bench.benchmark.tasks import openicl_api_infer, utils
    from ais_bench.benchmark.utils.config.message_constants import FMT, MESSAGE_SIZE

    if utils.create_message_share_memory is _initialize_aisbench_progress_ipc:
        return
    original = inspect.getsource(utils.create_message_share_memory)
    adaptation = inspect.getsource(_initialize_aisbench_progress_ipc)
    _write_json(Path(os.environ["PERF_BENCHMARK_PLATFORM_PROVENANCE"]), {
        "process_start_method": "fork",
        "platform": sys.platform,
        "original_function": "ais_bench.benchmark.tasks.utils.create_message_share_memory",
        "original_source_sha256": hashlib.sha256(original.encode()).hexdigest(),
        "original_source": original,
        "adaptation_source_sha256": hashlib.sha256(adaptation.encode()).hexdigest(),
        "adaptation_source": adaptation,
        "message_format": FMT,
        "message_size": MESSAGE_SIZE,
        "reason": "macOS page-sized SharedMemory buffer rejects whole-buffer assignment of a 24-byte progress message",
        "preserved": "original HTTP, response parsing, request timestamps, IPC consumers and metric calculations",
    })
    utils.create_message_share_memory = _initialize_aisbench_progress_ipc
    openicl_api_infer.create_message_share_memory = _initialize_aisbench_progress_ipc


def formal_wait_point_hook(environment: Mapping[str, str] | None = None) -> dict[str, Any] | None:
    """Stamp this Formal card. The stamp does not launch AISBench or prove a cause."""
    env = os.environ if environment is None else environment
    if env.get(FORMAL_ENV_ARM) != "1":
        return None
    return {
        "armed": True,
        "card": FORMAL_CARD,
        "clear": FORMAL_CLEAR,
        "launches_benchmark": False,
        "changes_timeout_default": False,
        "proves_cause": False,
        "formal_done": False,
        "live_result": False,
    }


def attach_formal_stamp(
    result: dict[str, Any], environment: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    stamp = formal_wait_point_hook(environment)
    if stamp is not None and result.get("tool") == "aisbench":
        result["formal_wait_point"] = stamp
    return result


def aisbench_main() -> None:
    install_aisbench_platform()
    from ais_bench.benchmark.cli.main import main

    main()


def run_aisbench(args: argparse.Namespace) -> dict[str, Any]:
    fixture = args.output / "dataset.jsonl"
    fixture.write_text(
        "".join(
            json.dumps({"question": prompt, "answer": "", "max_tokens": args.completion_tokens}) + "\n"
            for prompt in args.prompts
        ),
        encoding="utf-8",
    )
    config = args.output / "config.py"
    config.write_text(_aisbench_config(args, fixture), encoding="utf-8")
    # AISBench LocalRunner defines monitor_process inside launch(). macOS's
    # default spawn cannot pickle that local target. Select fork before imports
    # or worker threads, then invoke the unchanged official CLI main function.
    launcher = "from evalscope_aisbench import aisbench_main; aisbench_main()"
    command = [
        sys.executable, "-c", launcher, str(config),
        "-m", "perf", "--work-dir", str(args.output / "native"),
        "--num-prompts", str(args.count), "--num-warmups", "0",
        "--max-num-workers", "1", "--debug",
    ]
    env = os.environ.copy()
    runner_directory = Path(__file__).parent
    env["PYTHONPATH"] = os.pathsep.join([
        str(runner_directory / "aisbench_platform"), str(args.root),
        str(runner_directory),
    ])
    env["TOKENIZERS_PARALLELISM"] = "false"
    env["PERF_BENCHMARK_AIS_PLATFORM"] = "1"
    env["PERF_BENCHMARK_PLATFORM_PROVENANCE"] = str(args.output / "platform-provenance.json")
    if env.get(FORMAL_ENV_ARM) == "1":
        env[FORMAL_ENV_ARM] = "1"
        env[FORMAL_ENV_CARD] = FORMAL_CARD
        env[FORMAL_ENV_CLEAR] = FORMAL_CLEAR
    _write_json(args.output / "command.json", command)
    with (args.output / "native_cli.log").open("w", encoding="utf-8") as log:
        completed = subprocess.run(
            command, cwd=args.root, env=env, stdout=log, stderr=subprocess.STDOUT,
            check=False, timeout=args.timeout,
        )
    if completed.returncode:
        raise RuntimeError(
            f"AISBench exited {completed.returncode}; see {args.output / 'native_cli.log'}"
        )
    return {
        "entrypoint": "ais_bench.benchmark.cli.main",
        "process_start_method": "fork selected before original CLI imports (macOS LocalRunner compatibility)",
        "platform_provenance": str(args.output / "platform-provenance.json"),
        "command": command,
        "native_log": str(args.output / "native_cli.log"),
    }


def _number(value: Any) -> float | None:
    """Read the first numeric value from a native value with its display unit."""
    if value is None or str(value).strip() in {"", "N/A", "NA", "None", "-"}:
        return None
    number = float(str(value).split()[0])
    return number if math.isfinite(number) else None


def extract_evalscope(output: Path) -> dict[str, Any]:
    source = output / "native_result.json"
    result = json.loads(source.read_text(encoding="utf-8"))
    if len(result) != 1:
        raise ValueError("Expected exactly one native EvalScope comparison point")
    point = next(iter(result.values()))
    metrics = point["metrics"]
    databases = sorted((output / "native").rglob("benchmark_data.db"))
    if len(databases) != 1:
        raise ValueError("Expected exactly one native EvalScope SQLite database")
    with sqlite3.connect(databases[0]) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute(
            "SELECT request_id,success,start_time,completed_time,latency,"
            "first_chunk_latency,time_per_output_token,inter_token_latencies,"
            "prompt_tokens,completion_tokens,is_stream FROM result ORDER BY start_time"
        )]
    request_file = output / "native_request_facts.json"
    _write_json(request_file, rows)
    succeeded = [row for row in rows if row["success"]]
    normalized = {
        "tool": "evalscope",
        "requests_total": metrics["total_requests"],
        "requests_succeeded": metrics["succeed_requests"],
        "requests_failed": metrics["failed_requests"],
        "input_tokens_total": sum(row["prompt_tokens"] for row in succeeded),
        "output_tokens_total": sum(row["completion_tokens"] for row in succeeded),
        "duration_s": metrics["time_taken"],
        "request_throughput_rps": metrics["request_throughput"],
        "output_token_throughput_tps": metrics["output_token_throughput"],
        "e2e_mean_ms": metrics["avg_latency"] * 1000,
        "ttft_mean_ms": metrics["avg_ttft"],
        "tpot_mean_ms": metrics["avg_tpot"],
        "itl_mean_ms": metrics["avg_itl"],
        "stream": metrics["stream_requests"] > 0,
        "native_sources": [str(source), str(databases[0]), str(request_file)],
        "definitions": {
            "scope": "native successful request metrics; token totals read from native successful SQLite records",
            "e2e": "native response-completion latency; mean seconds converted to milliseconds",
            "ttft": "native first qualifying parsed response chunk latency",
            "tpot": "native per-output-token latency formula",
            "itl": "native inter-chunk latency; baseline has one content token per event",
            "non_streaming": "native TTFT/TPOT/ITL values retained, but only E2E and usage are compared with nonstreaming perf-benchmark metrics",
            "percentile_precision": "native JSON rounds latency percentiles to 0.01 seconds and TTFT/TPOT/ITL to 0.01 milliseconds",
        },
    }
    for row in point["percentiles"]["rows"]:
        if row["percentile"] not in {"50%", "90%", "99%"}:
            continue
        percentile = row["percentile"].rstrip("%")
        for native, normalized_name, multiplier in (
            ("latency", "e2e", 1000), ("ttft", "ttft", 1),
            ("tpot", "tpot", 1), ("itl", "itl", 1),
        ):
            value = row[native]
            normalized[f"{normalized_name}_p{percentile}_ms"] = (
                None if value is None else value * multiplier
            )
    return normalized


def extract_aisbench(output: Path) -> dict[str, Any]:
    sources = sorted((output / "native").glob("*/performances/mock-chat/fixed-prompt.json"))
    if not sources:
        raise ValueError("Expected a completed native AISBench summary")
    native_tables = {}
    for source in sources:
        stages = read_native_tables(source)
        duplicates = stages.keys() & native_tables.keys()
        if duplicates:
            raise ValueError(f"Duplicate native AISBench stages: {sorted(duplicates)}")
        native_tables.update(stages)
    total = native_tables.get("total", {"common": {}, "request": {}})
    common, native_rows = total["common"], total["request"]
    metadata = json.loads((output / "adapter_result.json").read_text(encoding="utf-8"))
    normalized: dict[str, Any] = {
        "tool": "aisbench",
        "stream": metadata["stream"],
        "native_tables": native_tables,
        "native_sources": [str(path) for source in sources for path in (source, source.with_suffix(".csv"))] + [
            str(p) for p in sorted((output / "native").glob(
                "*/performances/mock-chat/fixed-prompt_details.jsonl"
            ))
        ],
        "definitions": {
            "scope": "native DefaultPerfMetricCalculator total stage",
            "duration": "native max(request end) minus min(request start), converted from displayed milliseconds to seconds",
            "e2e": "native request duration from original HTTP client timing",
            "ttft": "native first response event latency",
            "tpot": "native per-request output token latency formula",
            "itl": "native flattened interval distribution; displayed N counts requests with decode intervals, not the flattened interval count",
            "non_streaming": "native TTFT/TPOT/ITL values retained where present; only E2E and usage are comparable for nonstreaming perf-benchmark",
            "platform": "fork plus sliced24byte progress IPC initialization; original request timing and metric code preserved",
        },
    }
    for native, key, multiplier in (
        ("Total Requests", "requests_total", 1),
        ("Success Requests", "requests_succeeded", 1),
        ("Failed Requests", "requests_failed", 1),
        ("Total Input Tokens", "input_tokens_total", 1),
        ("Total Generated Tokens", "output_tokens_total", 1),
        ("Benchmark Duration", "duration_s", 0.001),
        ("Request Throughput", "request_throughput_rps", 1),
        ("Output Token Throughput", "output_token_throughput_tps", 1),
    ):
        value = _number(common.get(native))
        normalized[key] = None if value is None else value * multiplier
    for native, key in (("E2EL", "e2e"), ("TTFT", "ttft"), ("TPOT", "tpot"), ("ITL", "itl")):
        row = native_rows.get(native)
        for column, statistic in (("Average", "mean"), ("Median", "p50"), ("P90", "p90"), ("P99", "p99")):
            normalized[f"{key}_{statistic}_ms"] = None if row is None else _number(row[column])
    return normalized


def extract(tool: str, output: Path) -> dict[str, Any]:
    normalized = {"evalscope": extract_evalscope, "aisbench": extract_aisbench}[tool](output)
    unavailable = []
    for key, value in normalized.items():
        if isinstance(value, float) and not math.isfinite(value):
            normalized[key] = None
            unavailable.append({"metric": key, "reason": "native report contains a non-finite value"})
    normalized["unavailable_native_values"] = unavailable
    _write_json(output / "normalized.json", normalized)
    return normalized


def run(args: argparse.Namespace) -> dict[str, Any]:
    from transformers import AutoTokenizer

    args.root = args.root.resolve()
    args.tokenizer = args.tokenizer.resolve()
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.prompts_file is None:
        args.prompts = [args.prompt] * args.count
    else:
        args.prompts_file = args.prompts_file.resolve()
        args.prompts = json.loads(args.prompts_file.read_text(encoding="utf-8"))
        if not isinstance(args.prompts, list) or not all(isinstance(prompt, str) for prompt in args.prompts):
            raise ValueError("--prompts-file must contain a JSON array of prompt strings")
        if len(args.prompts) != args.count:
            raise ValueError("--prompts-file length must equal --count; prompts are not cycled")
    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer, local_files_only=True)
    prompt_tokens = [len(tokenizer.encode(prompt, add_special_tokens=False)) for prompt in args.prompts]
    runner = {"evalscope": run_evalscope, "aisbench": run_aisbench}[args.tool]
    result = runner(args)
    result.update({
        "tool": args.tool,
        "root": str(args.root),
        "count": args.count,
        "concurrency": args.concurrency,
        "stream": args.stream,
        "base_url": args.base_url,
        "model": args.model,
        "prompt": args.prompt if args.prompts_file is None else None,
        "prompts_file": str(args.prompts_file) if args.prompts_file is not None else None,
        "prompt_tokens_local": prompt_tokens,
        "prompt_tokens_local_total": sum(prompt_tokens),
        "completion_tokens_limit": args.completion_tokens,
        "reasoning_effort": args.reasoning_effort,
        "disable_thinking": args.disable_thinking,
        "native_process_timeout_s": args.timeout if args.tool == "aisbench" else None,
        "artifacts": [str(p) for p in sorted(args.output.rglob("*")) if p.is_file()],
    })
    attach_formal_stamp(result)
    _write_json(args.output / "adapter_result.json", result)
    extract(args.tool, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", choices=["evalscope", "aisbench"], required=True)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--base-url")
    parser.add_argument("--tokenizer", type=Path)
    parser.add_argument("--model", default="mock-model")
    prompt_group = parser.add_mutually_exclusive_group()
    prompt_group.add_argument("--prompt", default=PROMPT)
    prompt_group.add_argument("--prompts-file", type=Path)
    parser.add_argument("--completion-tokens", type=int, default=8)
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--timeout", type=float, default=240,
                        help="Timeout in seconds for the AISBench native subprocess")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--extract-only", action="store_true")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction, default=True)
    args = parser.parse_args()
    if args.extract_only:
        extract(args.tool, args.output.resolve())
        print(json.dumps({"tool": args.tool, "normalized": str(args.output.resolve() / "normalized.json")}))
        return
    if any(value is None for value in (args.root, args.base_url, args.tokenizer, args.concurrency)):
        parser.error("running a benchmark requires --root, --base-url, --tokenizer and --concurrency")
    if args.count <= 0 or args.concurrency <= 0 or args.completion_tokens <= 0 or args.timeout <= 0:
        parser.error("--count, --concurrency, --completion-tokens and --timeout must be positive")
    result = run(args)
    print(json.dumps({"tool": args.tool, "result": str(args.output / "adapter_result.json"),
                      "artifacts": len(result["artifacts"])}))


if __name__ == "__main__":
    main()
