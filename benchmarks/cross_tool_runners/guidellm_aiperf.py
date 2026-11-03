"""Run the unmodified GuideLLM and AIPerf CLIs on a shared local fixture.

Both environments must contain editable installations of the corresponding
upstream checkout. This adapter sets workload controls and preserves upstream
reports; it does not implement their measurement or metric formulas.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time


ENV_ROOT = Path("/tmp/perf-benchmark-cross-tools-2026-10-13")
_LAUNCH_ENV_KEYS = (
    "HF_HUB_OFFLINE", "HF_DATASETS_OFFLINE", "TRANSFORMERS_OFFLINE",
    "TOKENIZERS_PARALLELISM", "NO_COLOR",
    "GUIDELLM__MAX_WORKER_PROCESSES", "GUIDELLM__MP_POLL_INTERVAL",
    "PERF_BENCHMARK_GUIDELLM_COMPLETION", "PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE",
    "PERF_BENCHMARK_GUIDELLM_DRAIN_WAIT_SECONDS",
    "PERF_BENCHMARK_GUIDELLM_FORMAL_CARD", "PERF_BENCHMARK_GUIDELLM_CLEAR",
)
SOURCE_ROOTS = {
    "guidellm": Path("/Users/zcw/Desktop/workspace/guidellm-main"),
    "aiperf": Path("/Users/zcw/Desktop/workspace/aiperf-main"),
}


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def _request_prompts(prompt: str, request_count: int, prompts: list[str] | None) -> list[str]:
    if request_count < 1:
        raise ValueError("request count must be positive")
    if prompts is None:
        return [prompt] * request_count
    if not isinstance(prompts, list) or not all(isinstance(item, str) for item in prompts):
        raise ValueError("prompts file must contain a JSON list of strings")
    if len(prompts) != request_count:
        raise ValueError("prompts file length must equal request count; prompts are not cycled")
    return prompts


def prepare_guidellm(
    output_dir: Path,
    base_url: str,
    tokenizer: Path,
    prompt: str,
    *,
    request_count: int = 40,
    concurrency: int = 1,
    stream: bool = True,
    completion_tokens: int = 8,
    prompts: list[str] | None = None,
    model: str = "mock-model",
    reasoning_effort: str | None = None,
    disable_thinking: bool = False,
    use_legacy_max_tokens: bool = False,
    env_root: Path = ENV_ROOT,
) -> list[str]:
    """Create an explicit GuideLLM scenario and return its official CLI command."""
    from transformers import AutoTokenizer

    if concurrency < 1 or completion_tokens < 1:
        raise ValueError("concurrency and completion token limit must be positive")
    request_prompts = _request_prompts(prompt, request_count, prompts)
    loaded_tokenizer = AutoTokenizer.from_pretrained(str(tokenizer), local_files_only=True)
    # Dataset output_tokens_count makes GuideLLM force ignore_eos=True;
    # the shared workload specifies a maximum and preserves natural EOS.
    extra_body = {"temperature": 0, "ignore_eos": False}
    if use_legacy_max_tokens:
        # GuideLLM's native chat formatter emits max_completion_tokens. Its
        # supported extras merge supplies the legacy limit accepted by Ollama.
        extra_body["max_tokens"] = completion_tokens
    if reasoning_effort is not None:
        extra_body["reasoning_effort"] = reasoning_effort
    if disable_thinking:
        extra_body["chat_template_kwargs"] = {"enable_thinking": False}
    output_dir.mkdir(parents=True, exist_ok=True)
    fixture = output_dir / "fixture.jsonl"
    fixture.write_text(
        "".join(
            json.dumps(
                {
                    "prompt": item,
                    "prompt_tokens_count": len(loaded_tokenizer(item, add_special_tokens=False).input_ids),
                    "output_tokens_count": completion_tokens,
                }
            ) + "\n"
            for item in request_prompts
        )
    )
    configuration = {
        "spec": {
            "backend": {
                "kind": "openai_http",
                "target": base_url,
                "model": model,
                "request_format": "/v1/chat/completions",
                "stream": stream,
                "validate_backend": False,
                "http2": False,
                "max_tokens": completion_tokens,
                "extras": {"body": extra_body},
            },
            "profile": {
                "kind": "concurrent",
                "streams": [concurrency],
                # Numeric zero selects a percent-based request boundary in
                # GuideLLM and can exclude the first/last serial request.
                # Empty phase configs have no duration or request limits.
                "warmup": {},
                "cooldown": {},
                "rampup_duration": 0,
            },
            "constraints": [{"kind": "max_requests", "count": request_count}],
            "tokenizer": {
                "kind": "huggingface_auto",
                "model": str(tokenizer),
                "load_kwargs": {"local_files_only": True},
            },
            "data": [{"kind": "json_file", "path": str(fixture)}],
            "data_preprocessors": [],
            "data_loader": {"kind": "pytorch", "num_workers": 0, "shuffle": False},
            "outputs": [{"kind": "json", "path": str(output_dir / "benchmarks.json")}],
            "seed": {"kind": "static", "value": 42},
        }
    }
    scenario = output_dir / "scenario.json"
    _write_json(scenario, configuration)
    return [str(env_root / "guidellm-env/bin/guidellm"), "run", "--config", str(scenario), "--disable-console"]


def prepare_aiperf(
    output_dir: Path,
    base_url: str,
    tokenizer: Path,
    prompt: str,
    *,
    request_count: int = 40,
    concurrency: int = 1,
    stream: bool = True,
    completion_tokens: int = 8,
    prompts: list[str] | None = None,
    model: str = "mock-model",
    reasoning_effort: str | None = None,
    disable_thinking: bool = False,
    use_legacy_max_tokens: bool = False,
    env_root: Path = ENV_ROOT,
) -> list[str]:
    """Create a fixed AIPerf dataset and return its official profiling command."""
    if concurrency < 1 or completion_tokens < 1:
        raise ValueError("concurrency and completion token limit must be positive")
    request_prompts = _request_prompts(prompt, request_count, prompts)
    output_dir.mkdir(parents=True, exist_ok=True)
    request_extra = {"temperature": 0}
    if reasoning_effort is not None:
        # SingleTurn.extra is the native per-request payload extension. Unlike
        # CLIConfig extra_inputs' repeated coercion, it preserves "none" as a
        # string instead of converting it to JSON null.
        request_extra["reasoning_effort"] = reasoning_effort
    if disable_thinking:
        request_extra["chat_template_kwargs"] = {"enable_thinking": False}
    fixture = output_dir / "fixture.jsonl"
    fixture.write_text(
        "".join(json.dumps({"text": item, "output_length": completion_tokens, "extra": request_extra}) + "\n"
                for item in request_prompts)
    )
    # AIPerf appends its endpoint to the base URL, so preserve the run-scoped
    # prefix and override the route explicitly rather than duplicating /v1.
    base = base_url.rstrip("/").removesuffix("/v1")
    command = [
        str(env_root / "aiperf-env/bin/aiperf"), "profile",
        "--model", model, "--endpoint-type", "chat",
        "--url", base, "--endpoint", "/v1/chat/completions",
        "--tokenizer", str(tokenizer),
        "--input-file", str(fixture), "--custom-dataset-type", "single_turn",
        "--dataset-sampling-strategy", "sequential", "--random-seed", "42",
        "--concurrency", str(concurrency), "--request-count", str(request_count),
        "--use-server-token-count", "--ui", "none",
        "--no-server-metrics", "--no-gpu-telemetry", "--export-level", "raw",
        "--output-artifact-dir", str(output_dir / "artifacts"),
    ]
    if stream:
        command.append("--streaming")
    if use_legacy_max_tokens:
        command.append("--use-legacy-max-tokens")
    return command


def run_cli(command: list[str], tool: str, output_dir: Path, timeout: float = 240) -> int:
    """Preserve exact argv, source identity, environment versions and CLI output."""
    environment = os.environ | {
        "HF_HUB_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false", "NO_COLOR": "1",
    }
    if tool == "guidellm":
        # Historical recipe keeps one worker and a 1s poll. The poll interval is
        # not a drain. Completion coordination patches request_updates so a
        # shutdown observed on timeout cannot drop the final queued update.
        environment |= {
            "GUIDELLM__MAX_WORKER_PROCESSES": "1",
            "GUIDELLM__MP_POLL_INTERVAL": "1",
        }
        environment = _completion().completion_subprocess_env(environment, output_dir)
    if tool == "aiperf":
        # AIPerf's offline loader sends every tokenizer name to HF
        # snapshot_download, including existing filesystem directories. Use
        # its normal local-directory path, verified to load this tokenizer
        # directly; keep dataset loading offline.
        environment.pop("HF_HUB_OFFLINE", None)
        environment.pop("TRANSFORMERS_OFFLINE", None)
    checkout = SOURCE_ROOTS[tool]
    revision = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        text=True, capture_output=True, check=False,
    )
    source_commit = revision.stdout.strip() if revision.returncode == 0 else None
    source_files = {
        str(path.relative_to(checkout)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(checkout.joinpath("src").rglob("*"))
        if path.is_file() and path.suffix in {".py", ".yaml"}
    }
    source_files["pyproject.toml"] = hashlib.sha256(checkout.joinpath("pyproject.toml").read_bytes()).hexdigest()
    python = str(Path(command[0]).parent / "python")
    versions = subprocess.check_output(
        [python, "-c", "import importlib.metadata,json; print(json.dumps({d.metadata['Name']:d.version for d in importlib.metadata.distributions()},sort_keys=True))"],
        text=True,
    )
    _write_json(output_dir / "command.json", {
        "argv": command, "cwd": str(checkout), "source_commit": source_commit,
        "source_identity": "git revision" if source_commit else "snapshot, git metadata unavailable",
        "source_files": source_files,
        "source_manifest_sha256": hashlib.sha256(json.dumps(source_files, sort_keys=True).encode()).hexdigest(),
        "environment": {key: environment.get(key) for key in _LAUNCH_ENV_KEYS},
        "dependencies": json.loads(versions),
        "warmup_requests": 0, "backend_validation": False if tool == "guidellm" else "tool default",
    })
    started = time.monotonic()
    with (output_dir / "launch.log").open("w") as log:
        completed = subprocess.run(
            command, cwd=checkout, env=environment,
            stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False,
        )
    _write_json(output_dir / "launch-result.json", {
        "exit_code": completed.returncode, "wall_seconds": time.monotonic() - started,
    })
    if tool == "guidellm":
        # Sibling verdict only. benchmarks.json stays the native report.
        _completion().write_launch_verdict(output_dir)
    return completed.returncode


def _completion():
    try:
        from benchmarks.cross_tool_runners import guidellm_completion as module
    except ImportError:
        import guidellm_completion as module
    return module


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", required=True, choices=["guidellm", "aiperf"])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--completion-tokens", type=int, default=8)
    parser.add_argument("--model", default="mock-model")
    parser.add_argument("--prompt", default="A " * 32)
    parser.add_argument("--prompts-file", type=Path, help="JSON list of exactly --requests prompts")
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--use-legacy-max-tokens", action="store_true")
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--env-root", type=Path, default=ENV_ROOT)
    parser.add_argument("--timeout", type=float, default=240)
    args = parser.parse_args()
    prompts = json.loads(args.prompts_file.read_text()) if args.prompts_file else None
    prepare = prepare_guidellm if args.tool == "guidellm" else prepare_aiperf
    command = prepare(
        args.output_dir.resolve(), args.base_url, args.tokenizer.resolve(), args.prompt,
        request_count=args.requests, concurrency=args.concurrency, stream=args.stream,
        completion_tokens=args.completion_tokens, model=args.model, env_root=args.env_root,
        reasoning_effort=args.reasoning_effort, use_legacy_max_tokens=args.use_legacy_max_tokens,
        disable_thinking=args.disable_thinking,
        prompts=prompts,
    )
    raise SystemExit(run_cli(command, args.tool, args.output_dir.resolve(), args.timeout))


if __name__ == "__main__":
    main()
