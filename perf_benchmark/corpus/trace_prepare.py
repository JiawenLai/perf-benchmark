"""Prepare source-specific production traces before a measured Run."""

from contextlib import ExitStack, closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random

import pyarrow as pa
import pyarrow.parquet as pq

from perf_benchmark.core.tokenization import ModelTokenizer
from .common import RowsWriter, local_path, positive, publish_directory, write_yaml
from .trace_sources import source_requests
from .trace_text import plain_text


TRACE_SCHEMA = pa.schema([
    ("artifact_version", pa.int16()), ("trace_source", pa.string()), ("session_id", pa.string()),
    ("turn_id", pa.string()), ("turn_order_key", pa.int64()), ("created_at", pa.string()),
    ("input_kind", pa.string()), ("request_json", pa.string()), ("input_tokens", pa.int32()),
    ("source_output_tokens", pa.int32()), ("requested_output_tokens", pa.int32()),
    ("source_session_id", pa.string()),
    ("metadata_json", pa.string()), ("causal_json", pa.string()),
])

def _sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _prepared_row(source, entry, request, kind, metadata, requested_output_tokens):
    return {
        "artifact_version": 3 if source == "agentx" else 2,
        "trace_source": source, "session_id": entry["session"],
        "turn_id": entry["id"], "turn_order_key": entry.get("turn_order_key", 0),
        "created_at": entry["created"], "input_kind": kind,
        "request_json": json.dumps(request, ensure_ascii=False, separators=(",", ":")),
        "input_tokens": entry["input"], "source_output_tokens": entry["output"],
        "requested_output_tokens": requested_output_tokens,
        "source_session_id": entry.get("source_session"),
        "metadata_json": json.dumps(metadata, ensure_ascii=False, separators=(",", ":")),
        "causal_json": json.dumps(entry["causal"], separators=(",", ":")) if entry.get("causal") else None,
    }


def _binding(source, mode, destination):
    selection = ("trace-causal" if (source == "agentx" and mode == "causal")
                 or (source == "servegen" and mode == "hashed-conversations") else "trace-timeline")
    scheduling = ({"max_active_sessions": 4, "max_concurrency": 2} if selection == "trace-causal"
                  else {"max_concurrency": 16, "max_pending_requests": 128})
    return {
        "loader": {"plugin": "hf-datasets", "settings": {"dataset": "parquet", "split": "train",
                                                   "data_files": str(Path(destination).absolute() / "data.parquet")}},
        "normalization": {"plugin": source, "settings": {}},
        "selector": {"plugin": selection, "settings": {}},
        "scheduler": {"plugin": selection, "settings": scheduling},
    }


def _counted_agentx_requests(entries, tokenizer):
    """Bound full-snapshot tokenization work without changing source request order."""
    batch, source_tokens = [], 0

    def counted():
        counts = tokenizer.count_chat_batch([entry["request"]["messages"] for entry in batch])
        for entry, count in zip(batch, counts, strict=True):
            yield {**entry, "input": count, "metadata": {
                **entry["metadata"], "source_input_tokens": entry["input"],
                "input_token_count_method": "local_chat_template",
            }}

    for entry in entries:
        if batch and (len(batch) == 4 or source_tokens + entry["input"] > 1_048_576):
            yield from counted()
            batch, source_tokens = [], 0
        batch.append(entry)
        source_tokens += entry["input"]
    if batch:
        yield from counted()


def prepare_trace(config, base, destination):
    if set(config) - {"source", "input", "source_uri", "source_revision", "model", "seed", "workers", "queue_capacity", "cache_max_bytes",
                       "root_interval_s", "mode", "servegen", "text_corpus"}:
        raise ValueError("unknown production trace preparation setting")
    source = config.get("source")
    if source not in {"agentx", "qwen-bailian", "mooncake", "burstgpt", "azure-2024", "servegen"}:
        raise ValueError("source must name one of the six official production trace sources")
    if source != "agentx" and "text_corpus" in config:
        raise ValueError("text_corpus is only supported by AgentX")
    if source == "agentx" and not config.get("text_corpus"):
        raise ValueError("AgentX requires an explicit local text_corpus")
    if source == "agentx" and set(config) & {"workers", "queue_capacity", "cache_max_bytes"}:
        raise ValueError("AgentX does not use workers, queue_capacity or cache_max_bytes")
    model = config.get("model")
    if not isinstance(model, dict) or set(model) != {"path", "context_tokens"}:
        raise ValueError("model settings are required")
    mode = config.get("mode", "timeline")
    if source == "agentx":
        if mode not in {"timeline", "causal"}:
            raise ValueError("AgentX mode must be timeline or causal")
        if "servegen" in config:
            raise ValueError("AgentX does not use ServeGen generator settings")
    elif source == "servegen":
        if mode not in {"timeline", "hashed-conversations"}:
            raise ValueError("ServeGen mode must be timeline or hashed-conversations")
        if mode == "hashed-conversations" and "servegen" in config:
            raise ValueError("hashed conversations do not use ServeGen generator settings")
        if "root_interval_s" in config or "source_revision" in config or "source_uri" in config:
            raise ValueError("ServeGen does not use AgentX root spacing or source provenance settings")
    elif mode != "timeline" or "root_interval_s" in config or "servegen" in config:
        raise ValueError("this source only supports timeline preparation")
    tokenizer = ModelTokenizer(local_path(base, model.get("path")))
    context = positive(model.get("context_tokens"), "context_tokens")
    seed = config.get("seed", 0)
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("seed must be an integer in [0, 2**64)")
    if source == "servegen":
        from .trace_servegen import servegen_requests
        entries, inputs, upstream = servegen_requests(config, base, tokenizer)
    else:
        input_path = local_path(base, config.get("input"))
        revision = config.get("source_revision")
        if not isinstance(revision, str) or not revision:
            raise ValueError("source_revision is required for official trace provenance")
        if source == "agentx":
            from .agentx_reconstruction import agentx_requests
            text_corpus = local_path(base, config["text_corpus"])
            entries = _counted_agentx_requests(agentx_requests(
                input_path, root_interval_s=config.get("root_interval_s"), mode=mode,
                tokenizer=tokenizer, text_corpus=text_corpus, seed=seed), tokenizer)
        else:
            entries = source_requests(source, input_path, root_interval_s=config.get("root_interval_s"), mode=mode)
        source_uri = config.get("source_uri")
        if source_uri is not None and (not isinstance(source_uri, str) or not source_uri.strip()):
            raise ValueError("source_uri must be a non-empty string")
        inputs, upstream = [input_path], {
            "uri": source_uri if source_uri is not None else input_path.resolve().as_uri(),
            "declared_revision": revision,
        }
        if source == "agentx":
            inputs.append(text_corpus)
    block_sizes = {"qwen-bailian": 16, "mooncake": 512}
    workers = positive(config.get("workers", 4), "workers")
    capacity = positive(config.get("queue_capacity", max(1, 1_048_576 // block_sizes[source])
                                   if source in block_sizes else 32), "queue_capacity")
    cache_max_bytes = positive(config.get("cache_max_bytes", 4 * 1024**3), "cache_max_bytes")
    with publish_directory(destination) as output, ExitStack() as scope:
        sampler = None
        if source in block_sizes:
            import tokenizers
            from perf_benchmark._native import TraceHashInflator
            if tokenizers.__version__ != "0.22.2":
                raise ValueError("production trace requires Python tokenizers 0.22.2")
            sampler = scope.enter_context(closing(TraceHashInflator(
                str(tokenizer.path / "tokenizer.json"), str(tokenizer.path / "tokenizer_config.json"),
                block_sizes[source], workers, capacity, cache_max_bytes, seed)))
        scope_key = None
        count = 0
        output_adjustments = {}
        rng = random.Random(seed)
        with RowsWriter(output / "data.parquet", TRACE_SCHEMA) as writer:
            for entry in entries:
                length, output_length = entry["input"], entry["output"]
                if (type(length) is not int or length <= 0 or type(output_length) is not int
                        or output_length < 0 or (output_length == 0 and source != "agentx")):
                    raise ValueError("source lengths must be positive integers; AgentX output may be zero")
                requested_output = max(1, output_length) if source == "agentx" else output_length
                if length + requested_output > context:
                    raise ValueError("source input plus requested output exceeds context_tokens")
                if "request" in entry:
                    request, kind = entry["request"], entry["kind"]
                else:
                    if entry.get("hashes") is not None:
                        key = entry.get("hash_scope", "dataset")
                        assert sampler is not None
                        if key != scope_key:
                            if scope_key is not None:
                                raise ValueError("hash scope changed")
                            sampler.set_scope(key)
                            scope_key = key
                        prompt = sampler.inflate(length, entry["hashes"])
                    else:
                        prompt = plain_text(tokenizer, length, rng)
                    # Validate composition as well as the native block boundaries.
                    # A tokenizer that changes counts across joins is unsupported.
                    if len(tokenizer.encode(prompt)) != length:
                        raise ValueError(f"{entry['id']}: generated text does not meet source input length")
                    request, kind = {"prompt": prompt}, "completion"
                metadata = {"trace_source": source, "trace_mode": "causal" if entry.get("causal") else "timeline",
                            "dataset_output_policy": "fixed", "quality_status": "not_applicable",
                            "source_request_id": entry["id"], **entry["metadata"]}
                if requested_output != output_length:
                    reason = "agentx_min_output_tokens"
                    metadata["adjustment_reason"] = reason
                    output_adjustments[reason] = output_adjustments.get(reason, 0) + 1
                writer.append(_prepared_row(source, entry, request, kind, metadata, requested_output))
                count += 1
        if not count:
            raise ValueError("official source produced no replayable requests")
        # Validate the published schema and row count before atomic rename.
        parquet = pq.ParquetFile(output / "data.parquet")
        if parquet.schema_arrow != TRACE_SCHEMA or parquet.metadata.num_rows != count:
            raise ValueError("prepared Parquet validation failed")
        hash_stats = None
        if sampler:
            hits, misses, partial_blocks, peak_cache_bytes = sampler.stats()
            hash_stats = {"hits": hits, "misses": misses,
                          "partial_blocks": partial_blocks,
                          "peak_cache_bytes": peak_cache_bytes}
        manifest = {"version": 3 if source == "agentx" else 2,
                    "source": source, "rows": count, "model_tokenizer": str(tokenizer.path),
                    "tokenizer_fingerprint": tokenizer.fingerprint, "context_tokens": context,
                    "output_token_adjustments": output_adjustments,
                    "seed": seed, "hash_block_sampling": "scoped_seeded_v1" if sampler else None,
                    "hash_generator": ({"backend": "rust", "algorithm": "sha256-chacha8-v1",
                                        "key": ["seed", "hash_scope", "hash_id", "block_tokens"],
                                        "tokenizer_strategy": "validated_special_token_boundary",
                                        "tokenizers_version": "0.22.2", "cache_max_bytes": cache_max_bytes,
                                        "stats": hash_stats} if sampler else None),
                    "inputs": [{"path": str(path.resolve()), "sha256": _sha256(path)} for path in inputs],
                    "upstream": upstream, "generated_at": datetime.now(timezone.utc).isoformat()}
        if source == "agentx":
            manifest["reconstruction"] = {
                "reference": "agentx-harness-1.0.7",
                "revision": "0f885254c30522e58b601848ca70d5bed1662694",
                "context_mode": "snapshot", "input_kind": "chat",
                "input_token_count_method": "local_chat_template",
                "text_corpus_sha256": _sha256(text_corpus),
            }
        write_yaml(output / "manifest.yaml", manifest)
        write_yaml(output / "input.yaml", _binding(source, config.get("mode", "timeline"), destination))
        return manifest
