"""Prepare distinct reproducible prompts and calibrate against Ollama usage."""

import argparse
import hashlib
import json
import random
import time
import urllib.request
from pathlib import Path

from transformers import AutoTokenizer

PREFIX = "Generate a numbered list of 1000 creative fictional city names. Output only the list. Keep going until all 1000 items are complete. Use these random words as inspiration:\n"
SUFFIX = "\nBegin the full numbered list now:\n1."
WORDS = "river stone cloud silver quiet forest winter summer north south east west moon star light green blue red gold white black bright deep calm warm cold soft dark clear wide long small large high low round glass iron copper bronze coral ocean valley hill coast island garden meadow lake rain snow wind fire water earth night dawn dusk sky field bridge road gate tower house palace harbor castle flower tree leaf grass sand wave pearl amber shadow dream music song story flame frost mist sun bird fox wolf deer horse tiger lion bear dragon crystal echo secret velvet marble willow cedar oak pine maple rose violet iris lotus cloud storm bloom spring autumn mountain desert".split()


def make_prompt(tokenizer, target: int, seed: int) -> str:
    rng = random.Random(seed)
    words = [word for word in WORDS if len(tokenizer.encode(" " + word, add_special_tokens=False)) == 1]
    if len(words) < 20:
        raise ValueError("not enough verified one-token words in actual tokenizer")
    sequence = [rng.choice(words) for _ in range(target)]
    for count in range(max(1, target - 150), target + 1):
        prompt = PREFIX + " ".join(sequence[:count]) + SUFFIX
        size = len(tokenizer.encode(prompt, add_special_tokens=False))
        if size == target:
            return prompt
        if size > target:
            break
    raise ValueError("unable to generate exact token count without altering instruction")


def probe(base: str, model: str, prompt: str, output_limit: int) -> dict:
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": output_limit, "stream": True, "stream_options": {"include_usage": True}, "temperature": 0, "reasoning_effort": "none"}
    request = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    frames = []
    started = time.perf_counter_ns()
    with urllib.request.urlopen(request, timeout=600) as response:
        status = response.status
        for line in response:
            at = time.perf_counter_ns()
            if line.startswith(b"data:"):
                data = line[5:].strip()
                if data == b"[DONE]":
                    frames.append({"elapsed_ms": (at-started)/1e6, "done": True})
                else:
                    frames.append({"elapsed_ms": (at-started)/1e6, "data": json.loads(data)})
    usages = [frame["data"]["usage"] for frame in frames if frame.get("data", {}).get("usage")]
    if len(usages) != 1:
        raise ValueError(f"expected one final usage record, got {len(usages)}")
    return {"status": status, "request": body, "usage": usages[0], "frames": frames, "wall_seconds": (time.perf_counter_ns()-started)/1e9, "timing_boundary": "Python urllib line-read diagnostic; not native benchmark transport timing"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokenizer", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--requests", type=int, default=8)
    parser.add_argument("--input-tokens", type=int, default=1024)
    parser.add_argument("--chat-overhead", type=int, default=12)
    parser.add_argument("--seed", type=int, default=20261013)
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--model", default="qwen3.5:0.8b")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    tokenizer = AutoTokenizer.from_pretrained(args.tokenizer, local_files_only=True)
    prompts = [make_prompt(tokenizer, args.input_tokens-args.chat_overhead, args.seed+i) for i in range(args.requests)]
    if len(set(prompts)) != len(prompts):
        raise ValueError("random prompts must be distinct")
    corpus = args.output / "prompts.json"
    corpus.write_text(json.dumps(prompts, ensure_ascii=False, indent=2) + "\n")
    manifest = {"seed": args.seed, "requests": len(prompts), "input_tokens_target_server_usage": args.input_tokens, "body_tokens": [len(tokenizer.encode(p, add_special_tokens=False)) for p in prompts], "chat_overhead_from_preflight": args.chat_overhead, "output_tokens_target": 256, "temperature": 0, "reasoning_effort": "none", "prompts_sha256": hashlib.sha256(corpus.read_bytes()).hexdigest(), "unique_prompts": len(set(prompts))}
    if args.probe:
        result = probe(args.base_url, args.model, prompts[0], 256)
        (args.output / "calibration.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
        manifest["calibration"] = {k: result[k] for k in ("usage", "wall_seconds", "status")}
        if result["usage"]["prompt_tokens"] != args.input_tokens:
            manifest["calibration_status"] = "input_mismatch"
        elif result["usage"]["completion_tokens"] != 256:
            manifest["calibration_status"] = "output_ended_before_target"
        else:
            manifest["calibration_status"] = "passed"
    (args.output / "workload-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
