"""Capture backend identity without changing the user-owned container."""

import argparse
import json
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--container", default="35b8269c439e")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    container = json.loads(subprocess.check_output(["docker", "inspect", args.container], text=True))[0]
    with urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=10) as response:
        version = json.load(response)
    recorded_names = {"OLLAMA_HOST", "OLLAMA_NUM_GPU", "OLLAMA_KEEP_ALIVE", "OLLAMA_MAX_LOADED_MODELS", "OLLAMA_MAX_TRANSFER_STREAMS", "OLLAMA_NUM_PARALLEL", "OLLAMA_MAX_QUEUE", "OLLAMA_FLASH_ATTENTION", "OLLAMA_KV_CACHE_TYPE"}
    relevant_environment = [item for item in container["Config"]["Env"] if item.split("=", 1)[0] in recorded_names]
    args.output.write_text(json.dumps({"captured_at": datetime.now(timezone.utc).isoformat(), "endpoint": "http://127.0.0.1:11434/v1", "model": "qwen3.5:0.8b", "ollama_version": version["version"], "container_id": container["Id"], "container_name": container["Name"], "image_tag": container["Config"]["Image"], "image_id": container["Image"], "started_at": container["State"]["StartedAt"], "environment": relevant_environment, "cpu_limit_nano": container["HostConfig"]["NanoCpus"], "memory_limit_bytes": container["HostConfig"]["Memory"], "container_configuration_changed_by_this_test": False, "initial_preflight_summaries": [
        {"request": {"model": "qwen3.5:0.8b", "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 32, "stream": True, "stream_options": {"include_usage": True}}, "status": 200, "usage": {"prompt_tokens": 11, "completion_tokens": 32, "total_tokens": 43}, "content_characters": 0, "reasoning_characters": 137, "finish_reason": "length", "source": "earlier live diagnostic; summarized, not a persisted raw-response capture"},
        {"request_parameters": {"max_tokens": 32, "temperature": 0, "reasoning_effort": "none"}, "prompt": "Hello", "usage": {"prompt_tokens": 13, "completion_tokens": 12, "total_tokens": 25}, "content": "Hello! How can I help you today? 😊", "reasoning_characters": 0, "wall_ms": 3505, "source": "earlier live diagnostic; summarized, not a benchmark metric"},
        {"request_parameters": {"max_completion_tokens": 1, "temperature": 0, "reasoning_effort": "none"}, "prompt": "Hello", "usage": {"prompt_tokens": 13, "completion_tokens": 12, "total_tokens": 25}, "finish_reason": "stop", "wall_ms": 2722, "conclusion": "max_completion_tokens did not constrain this deployed endpoint", "source": "earlier live diagnostic; summarized, not a benchmark metric"}
    ]}, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({"output": str(args.output), "version": version["version"], "container": args.container}))


if __name__ == "__main__":
    main()
