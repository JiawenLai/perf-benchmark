"""Download a pinned Qwen tokenizer and verify it against deployed Ollama GGUF.

This reads model metadata only. It does not load a model or generate responses.
The downloaded tokenizer is used for client-side estimates; OpenAI response
usage remains the authority for measured input and output token counts.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path

import requests


QWEN_REVISION = "2fc06364715b967f1860aea9cf38778875588b17"


def _download(url: str, payload: dict | None = None) -> tuple[bytes, dict[str, str]]:
    response = requests.request(
        "GET" if payload is None else "POST", url, json=payload, timeout=60
    )
    response.raise_for_status()
    return response.content, dict(response.headers.items())


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def prepare(args: argparse.Namespace) -> dict:
    from transformers import AutoTokenizer

    args.tokenizer_dir.mkdir(parents=True, exist_ok=True)
    args.metadata_dir.mkdir(parents=True, exist_ok=True)
    service = args.ollama_url.rstrip("/")
    show_raw, _ = _download(
        service + "/api/show", {"model": args.model, "verbose": True}
    )
    show = json.loads(show_raw)
    info = show["model_info"]
    if info["tokenizer.ggml.pre"] != "qwen35":
        raise ValueError("Expected deployed tokenizer.ggml.pre=qwen35")
    if info["tokenizer.ggml.model"] != "gpt2":
        raise ValueError("Expected deployed tokenizer.ggml.model=gpt2")

    files = ["tokenizer.json", "tokenizer_config.json", "chat_template.jinja"]
    prefix = f"{args.hf_base.rstrip('/')}/{args.hf_repo}/resolve/{args.hf_revision}"
    with ThreadPoolExecutor(max_workers=4) as pool:
        downloads = dict(zip(files, pool.map(_download, [f"{prefix}/{n}" for n in files])))
    tokenizer_json = json.loads(downloads["tokenizer.json"][0])
    tokenizer_config = json.loads(downloads["tokenizer_config.json"][0])
    vocabulary = info["tokenizer.ggml.tokens"]
    native_merges = info["tokenizer.ggml.merges"]
    hf_vocabulary = tokenizer_json["model"]["vocab"]
    additions = tokenizer_config["added_tokens_decoder"]
    hf_merges = [
        " ".join(merge) if isinstance(merge, list) else merge
        for merge in tokenizer_json["model"]["merges"]
    ]
    vocabulary_mismatches = sum(vocabulary[token_id] != token for token, token_id in hf_vocabulary.items())
    added_token_mismatches = sum(vocabulary[int(token_id)] != value["content"] for token_id, value in additions.items())
    merge_mismatches = sum(a != b for a, b in zip(native_merges, hf_merges, strict=True))
    if vocabulary_mismatches or added_token_mismatches or merge_mismatches:
        raise ValueError("Downloaded tokenizer token IDs or merges differ from deployed GGUF")
    regex = tokenizer_json["pre_tokenizer"]["pretokenizers"][0]["pattern"]["Regex"]
    if "\\p{M}" not in regex:
        raise ValueError("Downloaded tokenizer does not contain Qwen35 combining-mark pretokenization")
    for name, (data, _) in downloads.items():
        (args.tokenizer_dir / name).write_bytes(data)

    tokenizer = AutoTokenizer.from_pretrained(
        args.tokenizer_dir, local_files_only=True, use_fast=True
    )
    if not tokenizer.is_fast:
        raise ValueError("The exact downloaded tokenizer.json must be used by a fast tokenizer")
    local_probes = []
    for text in ["Hello", " A" * 8, "你好", "e\u0301", "<think>", "</think>"]:
        ids = tokenizer.encode(text, add_special_tokens=False)
        local_probes.append({"text": text, "token_ids": ids, "count": len(ids)})
    tags_raw, _ = _download(service + "/api/tags")
    tags = json.loads(tags_raw)
    selected = [model for model in tags["models"] if model["name"] == args.model]
    if len(selected) != 1:
        raise ValueError("The deployed model must appear once in Ollama /api/tags")
    with gzip.GzipFile(str(args.metadata_dir / "ollama-show.json.gz"), "wb", mtime=0) as file:
        file.write(show_raw)
    (args.metadata_dir / "ollama-tags.json").write_bytes(tags_raw)
    manifest = {
        "model": args.model,
        "model_digest": selected[0]["digest"],
        "ollama_url": service,
        "model_details": show["details"],
        "ollama_template": show.get("template"),
        "ollama_parameters": show.get("parameters"),
        "ollama_show_sha256": hashlib.sha256(show_raw).hexdigest(),
        "hf_repo": args.hf_repo,
        "hf_revision": args.hf_revision,
        "official_source": f"https://huggingface.co/{args.hf_repo}/tree/{args.hf_revision}",
        "download_base": args.hf_base,
        "tokenizer_dir": str(args.tokenizer_dir.resolve()),
        "files": {
            name: {"url": f"{prefix}/{name}", "bytes": len(data),
                   "sha256": hashlib.sha256(data).hexdigest(), "headers": headers}
            for name, (data, headers) in downloads.items()
        },
        "validation": {
            "gguf_pre": info["tokenizer.ggml.pre"],
            "gguf_vocabulary_size": len(vocabulary),
            "hf_base_vocabulary_size": len(hf_vocabulary),
            "hf_added_tokens_checked": len(additions),
            "merges_checked": len(hf_merges),
            "vocabulary_mismatches": vocabulary_mismatches,
            "added_token_mismatches": added_token_mismatches,
            "merge_mismatches": merge_mismatches,
            "regex": regex,
            "normalizer": tokenizer_json["normalizer"],
            "tokenizer_class": type(tokenizer).__name__,
            "fast": tokenizer.is_fast,
            "transformers_version": importlib.metadata.version("transformers"),
            "tokenizers_version": importlib.metadata.version("tokenizers"),
            "local_probes": local_probes,
            "scope": "Complete downloaded base vocabulary, configured added-token IDs and ordered merges match deployed GGUF; client token counts exclude Ollama chat template and remain estimates.",
        },
    }
    _write_json(args.metadata_dir / "tokenizer-manifest.json", manifest)
    return {"tokenizer_dir": str(args.tokenizer_dir), "metadata_dir": str(args.metadata_dir),
            "model_digest": manifest["model_digest"], "validation": manifest["validation"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen3.5:0.8b")
    parser.add_argument("--hf-base", default="https://huggingface.co")
    parser.add_argument("--hf-repo", default="Qwen/Qwen3.5-0.8B")
    parser.add_argument("--hf-revision", default=QWEN_REVISION)
    parser.add_argument("--tokenizer-dir", type=Path, required=True)
    parser.add_argument("--metadata-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args), ensure_ascii=False))


if __name__ == "__main__":
    main()
