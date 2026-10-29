"""Run the pinned official SGLang serving benchmark without its inference imports.

The native CLI, dataset loader, HTTP timing and metric calculation are unchanged.
Only package initializers and an unused GPU disaggregation constant import are
scoped out. The constant is read verbatim from the same official checkout.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import hashlib
import importlib
import importlib.metadata
import json
import math
import subprocess
import sys
import types
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE = REPO / ".scratch/real-serving-2026-10-28/sglang-source"


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def namespace(name: str, path: Path) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    module.__package__ = name
    sys.modules[name] = module
    return module


def load_native(source: Path):
    package = source / "python/sglang"
    for name, directory in (("sglang", package), ("sglang.srt", package / "srt"),
                            ("sglang.srt.utils", package / "srt/utils"),
                            ("sglang.srt.disaggregation", package / "srt/disaggregation")):
        namespace(name, directory)
    constant_path = package / "srt/disaggregation/utils.py"
    tree = ast.parse(constant_path.read_text())
    assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "FAKE_BOOTSTRAP_HOST"
                              for target in node.targets))
    constant_module = types.ModuleType("sglang.srt.disaggregation.utils")
    constant_module.FAKE_BOOTSTRAP_HOST = ast.literal_eval(assignment.value)
    sys.modules[constant_module.__name__] = constant_module
    return importlib.import_module("sglang.benchmark.serving")


def prepare(args) -> tuple[list[str], list[str]]:
    prompts = json.loads(args.prompts_file.read_text())
    if len(prompts) != args.requests or not all(isinstance(p, str) and p for p in prompts):
        raise ValueError("exactly requests nonempty shared prompts are required")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    extra = {"temperature": 0, "stream_options": {"include_usage": True}}
    if args.disable_thinking:
        extra["chat_template_kwargs"] = {"enable_thinking": False}
    fixture = args.output_dir / "fixture.jsonl"
    fixture.write_text("".join(json.dumps({"messages": [{"role": "user", "content": prompt}],
                                          "max_tokens": args.completion_tokens, **extra},
                                         ensure_ascii=False) + "\n" for prompt in prompts))
    native_argv = [
        "sglang.benchmark.serving", "--backend", "sglang-oai-chat",
        "--base-url", args.base_url.rstrip("/").removesuffix("/v1"),
        "--model", args.model, "--served-model-name", args.model,
        "--tokenizer", str(args.tokenizer.resolve()),
        "--dataset-name", "openai", "--dataset-path", str(fixture.resolve()),
        "--num-prompts", str(args.requests), "--sharegpt-output-len", str(args.completion_tokens),
        "--max-concurrency", str(args.concurrency), "--request-rate", "inf", "--seed", "42",
        "--warmup-requests", "0", "--disable-ignore-eos", "--disable-tqdm",
        "--ready-check-timeout-sec", "0", "--output-details",
        "--output-file", str((args.output_dir / "native-result.jsonl").resolve()),
        "--extra-request-body", json.dumps(extra, separators=(",", ":")),
    ]
    return native_argv, prompts


def input_token_integrity(native_total: int, records: list[dict]) -> dict:
    """Keep the official native input field beside server usage and the local template.

    SGLang's OpenAI loader estimates ``prompt_len`` with the default thinking-on
    template. Requests in this matrix disable thinking, and ``output.prompt_len``
    is then the service usage. Those are two reported totals. The closed-thinking
    template total is a third source. None of them replaces another.
    """
    successful = [record for record in records if record["output"]["success"]]
    observed = sum(record["output"]["prompt_len"] for record in successful) if successful else None
    expected = sum(record["expected_prompt_tokens"] for record in successful) if successful else None
    loader = sum(record["native_initial_prompt_tokens"] for record in successful) if successful else None
    overwritten = bool(successful) and all(
        record["output"]["prompt_len"] != record["native_initial_prompt_tokens"] for record in successful)
    if observed is None:
        status = "unavailable"
        reason = "No successful request retained a prompt length. The official aggregate is unchanged and usage is not invented."
    elif native_total == observed == expected:
        status = "matched"
        reason = "Official aggregate, per-request server usage, and the closed-thinking template total are the same number."
    elif loader is not None and native_total == loader and observed != native_total and overwritten:
        status = "dual_sourced"
        reason = (
            "Official OpenAI dataset loader estimates prompt_len with the default thinking-on template; "
            "requests disable thinking and per-request output.prompt_len is server usage. "
            "The official aggregate stays the native field. Usage and the closed-thinking template stay separate. "
            "This known split does not make the input count indeterminate."
        )
    else:
        status = "mismatch"
        reason = (
            "Input totals disagree outside the known loader-estimate versus server-usage split. "
            "The official aggregate is preserved unchanged."
        )
    return {
        "status": status,
        "native_formal_total": native_total,
        "loader_estimate_total": loader,
        "native_request_server_usage_total": observed,
        "exact_closed_thinking_template_total": expected,
        "reason": reason,
    }


def normalize(directory: Path, records: list[dict]) -> dict:
    path = directory / "native-result.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if len(rows) != 1:
        raise ValueError("expected one native SGLang report")
    native = rows[0]
    succeeded = sum(record["output"]["success"] for record in records)
    if succeeded != native["completed"]:
        raise ValueError("native completed count differs from original RequestFuncOutput facts")
    mapping = {
        "ttft_ms": ("mean_ttft_ms", "ms", "first nonempty content/reasoning - request start"),
        "e2e_ms": ("mean_e2e_latency_ms", "ms", "last parsed SSE event including DONE - request start"),
        "tpot_ms": ("mean_tpot_ms", "ms", "native per-request latency minus TTFT / output_len minus one"),
        "itl_ms": ("mean_itl_ms", "ms", "native pooled nonempty-content event gaps"),
        "request_throughput": ("request_throughput", "requests/s", "native completed / benchmark duration"),
        "output_token_throughput": ("output_throughput", "tokens/s", "native total output tokens / benchmark duration"),
    }
    metrics, unavailable = {}, {}
    for canonical, (name, unit, definition) in mapping.items():
        value = native.get(name)
        if not isinstance(value, (int, float)) or not math.isfinite(value):
            unavailable[canonical] = "native report missing or non-finite value"
            continue
        suffix = name.removeprefix("mean_")
        statistics = {key: val for key, val in native.items()
                      if key == name or key.endswith("_" + suffix)}
        metrics[canonical] = {"value": value, "unit": unit, "native_name": name,
                              "native_statistics": statistics, "definition": definition,
                              "window": {"kind": "native_benchmark_duration", "duration_seconds": native["duration"]}}
    successful_records = [record for record in records if record["output"]["success"]]
    integrity = input_token_integrity(native["total_input_tokens"], records)
    return {"tool": "sglang", "counts": {
        "submitted": len(records), "succeeded": succeeded, "failed": len(records) - succeeded,
        "input_tokens": native["total_input_tokens"], "output_tokens": native["total_output_tokens"]},
        "input_token_sources": {
            "official_native_field": integrity["native_formal_total"],
            "server_usage": integrity["native_request_server_usage_total"],
            "closed_thinking_template": integrity["exact_closed_thinking_template_total"],
        },
        "metrics": metrics, "unavailable": unavailable,
        "raw": {"native_report": str(path), "request_records": str(directory / "request_outputs.json")},
        "metric_integrity": {"input_tokens": integrity},
        "usage_validation": {
            "prompt_counts_match_exact_template": all(record["output"]["prompt_len"] == record["expected_prompt_tokens"]
                                                       for record in successful_records) if successful_records else None,
            "native_prompt_count_was_updated_from_server": all(record["output"]["prompt_len"] != record["native_initial_prompt_tokens"]
                                                                for record in successful_records) if successful_records else None,
            "completion_within_requested_limit": all(0 <= record["output"]["output_len"] <= record["requested_output_tokens"]
                                                       for record in successful_records) if successful_records else None,
            "note": "Native parser token fields retained; correct closed-thinking prompt counts differ from loader's default-thinking estimates, demonstrating server usage overwrite. No raw transport interception."}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--prompts-file", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=16)
    parser.add_argument("--completion-tokens", type=int, default=128)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--check-import", action="store_true")
    args = parser.parse_args()
    args.source_root = args.source_root.resolve()
    args.output_dir = args.output_dir.resolve()
    native = load_native(args.source_root)
    if args.check_import:
        print(json.dumps({"loaded": native.__file__, "torch_imported": "torch" in sys.modules}))
        return
    native_argv, prompts = prepare(args)
    if args.prepare_only:
        print(json.dumps({"native_argv": native_argv, "requests": len(prompts)}))
        return
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(args.tokenizer.resolve()), local_files_only=True)
    expected = {}
    for prompt in prompts:
        messages = [{"role": "user", "content": prompt}]
        key = json.dumps(messages, ensure_ascii=False)
        text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                             enable_thinking=not args.disable_thinking)
        expected[key] = len(tokenizer.encode(text, add_special_tokens=False))
    package = args.source_root / "python/sglang"
    source_files = {str(path.relative_to(args.source_root)): file_hash(path)
                    for path in sorted(package.rglob("*.py"))}
    write(args.output_dir / "command.json", {
        "argv": sys.argv, "native_cli_argv": native_argv,
        "source_commit": subprocess.check_output(["git", "-C", str(args.source_root), "rev-parse", "HEAD"], text=True).strip(),
        "official_docs": "https://github.com/sgl-project/sglang/blob/main/docs/docs/developer_guide/bench_serving.mdx",
        "source_files": source_files, "torch_imported": "torch" in sys.modules,
        "import_scope": "unchanged official benchmark/datasets/network modules; package initializers omitted; unrelated FAKE_BOOTSTRAP_HOST constant extracted from same source instead of importing GPU disaggregation code",
        "dependencies": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()},
    })
    records = []
    original = native.ASYNC_REQUEST_FUNCS["sglang-oai-chat"]

    async def capture_output(request_func_input, pbar=None):
        output = await original(request_func_input, pbar)
        records.append((request_func_input, output))
        return output

    native.ASYNC_REQUEST_FUNCS["sglang-oai-chat"] = capture_output
    sys.argv = native_argv
    try:
        native.cli_main()
    finally:
        records = [{"output": dataclasses.asdict(output),
                    "native_initial_prompt_tokens": request.prompt_len,
                    "expected_prompt_tokens": expected[json.dumps(request.prompt, ensure_ascii=False)],
                    "messages_sha256": hashlib.sha256(json.dumps(request.prompt, ensure_ascii=False).encode()).hexdigest(),
                    "requested_output_tokens": request.output_len}
                   for request, output in records]
        write(args.output_dir / "request_outputs.json", records)
    result = normalize(args.output_dir, records)
    write(args.output_dir / "normalized.json", result)
    if result["counts"]["submitted"] != args.requests or result["counts"]["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
