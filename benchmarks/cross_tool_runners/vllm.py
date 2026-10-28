"""Run vLLM's original serving benchmark without loading its inference engine.

This calls the official async ``benchmark`` function. A scoped source loader
omits imports used exclusively by CLI dataset construction, engine utilities
and tokenizer factories. All benchmark, HTTP request and metric function bodies
are executed unchanged from the local upstream checkout. This verifies the
serving benchmark client; it does not verify installation of the vLLM engine.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
from dataclasses import asdict, dataclass
import hashlib
import importlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import types
from typing import Any


SOURCE_ROOT = Path("/Users/zcw/Desktop/workspace/vllm-main")
EXCLUDED_IMPORTS = {
    "vllm.benchmarks.datasets",
    "vllm.tokenizers",
    "vllm.utils.argparse_utils",
    "vllm.utils.gc_utils",
    "vllm.utils.network_utils",
}


def _namespace(name: str, path: Path) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    module.__package__ = name
    sys.modules[name] = module
    return module


def load_official_benchmark(root: Path = SOURCE_ROOT) -> tuple[types.ModuleType, dict[str, Any]]:
    """Load original benchmark code while avoiding unused inference imports."""
    for name, path in (
        ("vllm", root / "vllm"),
        ("vllm.benchmarks", root / "vllm/benchmarks"),
        ("vllm.benchmarks.lib", root / "vllm/benchmarks/lib"),
        ("vllm.tokenizers", root / "vllm/tokenizers"),
    ):
        _namespace(name, path)
    protocol = importlib.import_module("vllm.tokenizers.protocol")
    dataset_path = root / "vllm/benchmarks/datasets/datasets.py"
    dataset_tree = ast.parse(dataset_path.read_text(), filename=str(dataset_path))
    sample_class = next(
        node for node in dataset_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "SampleRequest"
    )
    future = ast.parse("from __future__ import annotations").body[0]
    dataset_module = types.ModuleType("vllm.benchmarks.datasets")
    dataset_module.__dict__.update(dataclass=dataclass, Any=Any)
    sys.modules[dataset_module.__name__] = dataset_module
    exec(
        compile(ast.Module(body=[future, sample_class], type_ignores=[]), str(dataset_path), "exec"),
        dataset_module.__dict__,
    )
    serve_path = root / "vllm/benchmarks/serve.py"
    source = serve_path.read_text()
    tree = ast.parse(source, filename=str(serve_path))
    excluded = [
        node.module for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module in EXCLUDED_IMPORTS
    ]
    tree.body = [future] + [
        node for node in tree.body
        if not isinstance(node, ast.ImportFrom) or node.module not in EXCLUDED_IMPORTS
    ]
    module = types.ModuleType("vllm.benchmarks.serve")
    module.__file__ = str(serve_path)
    module.__package__ = "vllm.benchmarks"
    module.__dict__.update(
        SampleRequest=dataset_module.SampleRequest,
        TokenizerLike=protocol.TokenizerLike,
    )
    sys.modules[module.__name__] = module
    exec(compile(tree, str(serve_path), "exec"), module.__dict__)
    provenance = {
        "entrypoint": "vllm.benchmarks.serve.benchmark",
        "qualification": "scoped programmatic client entrypoint; unused CLI/engine imports omitted",
        "excluded_imports": excluded,
        "source_files": {
            str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (
                serve_path, dataset_path,
                root / "vllm/benchmarks/lib/endpoint_request_func.py",
                root / "vllm/benchmarks/lib/ready_checker.py",
                root / "vllm/benchmarks/lib/utils.py",
                root / "vllm/tokenizers/protocol.py",
                root / "vllm/logger.py",
                root / "vllm/envs.py",
            )
        },
    }
    return module, provenance


async def run(args: argparse.Namespace) -> None:
    import numpy as np
    from transformers import AutoTokenizer

    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    module, qualification = load_official_benchmark(args.source_root)
    tokenizer = AutoTokenizer.from_pretrained(str(args.tokenizer.resolve()), local_files_only=True)
    prompts = json.loads(args.prompts_file.read_text()) if args.prompts_file else [args.prompt] * args.requests
    if not isinstance(prompts, list) or not all(isinstance(item, str) for item in prompts):
        raise ValueError("prompts file must contain a JSON list of strings")
    if len(prompts) != args.requests:
        raise ValueError("prompts file length must equal request count; prompts are not cycled")
    prompt_lengths = [len(tokenizer(item, add_special_tokens=False).input_ids) for item in prompts]
    samples = [
        module.SampleRequest(prompt=prompt, prompt_len=prompt_len, expected_output_len=args.completion_tokens)
        for prompt, prompt_len in zip(prompts, prompt_lengths, strict=True)
    ]
    random.seed(42)
    np.random.seed(42)
    request_outputs = []
    original_request = module.ASYNC_REQUEST_FUNCS["openai-chat"]

    async def capture_output(*positional, **keyword):
        # Original transport takes every timestamp and computes each request
        # result. Retain its object after completion; serialize after the run.
        result = await original_request(*positional, **keyword)
        request_outputs.append(result)
        return result

    module.ASYNC_REQUEST_FUNCS["openai-chat"] = capture_output
    base = args.base_url.rstrip("/").removesuffix("/v1")
    extra_body = {"max_tokens": args.completion_tokens, "temperature": 0}
    if args.reasoning_effort is not None:
        extra_body["reasoning_effort"] = args.reasoning_effort
    if args.disable_thinking:
        extra_body["chat_template_kwargs"] = {"enable_thinking": False}
    parameters = {
        "endpoint_type": "openai-chat", "api_url": base + "/v1/chat/completions",
        "base_url": base, "model_id": args.model, "model_name": args.model,
        "request_rate": math.inf, "burstiness": 1.0, "disable_tqdm": True,
        "num_warmups": 0, "profile": False,
        "selected_percentile_metrics": ["ttft", "tpot", "itl", "e2el"],
        "selected_percentiles": [50.0, 90.0, 99.0], "ignore_eos": False,
        "goodput_config_dict": {}, "max_concurrency": args.concurrency,
        "lora_modules": None, "extra_headers": None, "extra_body": extra_body,
        "logprobs": None, "ready_check_timeout_sec": 20,
    }
    revision = subprocess.run(
        ["git", "-C", str(args.source_root), "rev-parse", "HEAD"],
        text=True, capture_output=True, check=False,
    )
    source_commit = revision.stdout.strip() if revision.returncode == 0 else None
    provenance = {
        **qualification,
        "source_commit": source_commit,
        "source_identity": "git revision" if source_commit else "snapshot, git metadata unavailable",
        "source_manifest_sha256": hashlib.sha256(json.dumps(qualification["source_files"], sort_keys=True).encode()).hexdigest(),
        "argv": sys.argv, "python_executable": sys.executable,
        "dependencies": {
            dist.metadata["Name"]: dist.version for dist in importlib.metadata.distributions()
        },
        "parameters": parameters | {"request_rate": "inf"},
        "requests": args.requests, "prompts_file": str(args.prompts_file.resolve()) if args.prompts_file else None,
        "prompt": args.prompt if args.prompts_file is None else None,
        "prompt_tokens_local": prompt_lengths,
        "completion_tokens_limit": args.completion_tokens,
        "stream": True, "warmup_requests": 0,
        "expected_readiness_probe_requests": 1,
        "observation": "retain original RequestFuncOutput objects after request completion; serialize after benchmark",
        "environment": {key: os.environ.get(key) for key in (
            "HF_HUB_OFFLINE", "HF_DATASETS_OFFLINE", "PYTHONDONTWRITEBYTECODE"
        )},
    }
    (output / "command.json").write_text(json.dumps(provenance, indent=2) + "\n")
    result = await module.benchmark(
        task_type=module.TaskType.GENERATION, tokenizer=tokenizer,
        input_requests=samples, **parameters,
    )
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    measured_starts = set(result["start_times"])
    (output / "request_outputs.json").write_text(json.dumps([
        {"phase": "measurement" if item.start_time in measured_starts else "readiness", **asdict(item)}
        for item in request_outputs
    ], indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, default=SOURCE_ROOT)
    parser.add_argument("--requests", type=int, default=40)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--completion-tokens", type=int, default=8)
    parser.add_argument("--model", default="mock-model")
    parser.add_argument("--prompt", default="A " * 32)
    parser.add_argument("--prompts-file", type=Path, help="JSON list of exactly --requests prompts")
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--disable-thinking", action="store_true")
    parser.add_argument("--check-import", action="store_true")
    args = parser.parse_args()
    if args.requests < 1 or args.concurrency < 1 or args.completion_tokens < 1:
        parser.error("requests, concurrency and completion token limit must be positive")
    if args.check_import:
        module, qualification = load_official_benchmark(args.source_root)
        print(json.dumps({"loaded": module.benchmark.__module__, **qualification}, indent=2))
        return
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
