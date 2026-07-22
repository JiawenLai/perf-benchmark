from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ALIASES = {
    "synthetic",
    "multiturn-synthetic",
    "shakespeare",
    "random-rerank",
    "random-audio",
    "random-mm",
}
_SYNTHETIC_FIELDS = {
    "synthetic_base_dataset_path": str,
    "synthetic_base_dataset_type": str,
    "synthetic_input_len": int,
    "synthetic_max_image_resolution": int,
    "synthetic_mean": int,
    "synthetic_output_len": int,
    "synthetic_prefix_len": int,
    "synthetic_prefix_num": int,
    "synthetic_prompt_num": int,
    "synthetic_range_ratio": float,
    "synthetic_sample_dist": str,
    "synthetic_stddev": int,
}
_DISTRIBUTIONS = {
    "common_prefix_num_tokens_distribution",
    "num_tokens_distribution",
    "num_turns_distribution",
    "output_num_tokens_distribution",
    "prefix_num_tokens_distribution",
}


@dataclass(frozen=True, slots=True)
class SyntheticTranslation:
    path: Path
    adapter: str
    builder: str
    fixed_output_tokens: int | None = None


def add_cli_arguments(parser: argparse.ArgumentParser) -> None:
    for name, value_type in _SYNTHETIC_FIELDS.items():
        parser.add_argument("--" + name.replace("_", "-"), type=value_type)
    for name in _DISTRIBUTIONS:
        parser.add_argument("--" + name.replace("_", "-"))


def collect_cli_options(args: dict[str, Any]) -> dict[str, Any]:
    synthetic, conversation = {}, {}
    for name in _SYNTHETIC_FIELDS:
        if (value := args.pop(name, None)) is not None:
            field = name.removeprefix("synthetic_")
            synthetic["num" if field == "prompt_num" else field] = value
    for name in _DISTRIBUTIONS:
        if (value := args.pop(name, None)) is not None:
            conversation[name] = value
    result = {"synthetic_data": synthetic} if synthetic else {}
    if conversation:
        result["conversation_generation"] = conversation
    return result


def materialize(
    dataset: Mapping[str, Any],
    *,
    mode: str,
    result_dir: Path,
    seed: int,
    model: str,
    base_dir: Path,
    custom_source: tuple[Path, str, str, str | None] | None = None,
) -> SyntheticTranslation | None:
    dataset_type = str(dataset.get("dataset_type", ""))
    if dataset_type not in ALIASES:
        return None
    synthetic = _mapping(dataset.get("synthetic_data"), "synthetic_data")
    conversation = _mapping(dataset.get("conversation_generation"), "conversation_generation")
    count = _positive(
        synthetic.get("num")
        or _first(dataset.get("num_prompts"))
        or conversation.get("num_conversations")
        or (1024 if dataset_type in {"synthetic", "multiturn-synthetic"} else 100),
        "synthetic count",
    )
    manifest: dict[str, Any] = {"count": count, "seed": seed}
    adapter, builder, fixed = "openai-messages", "independent", None
    if dataset_type == "random-rerank":
        total = _positive(synthetic.get("input_len", 672), "synthetic input_len")
        manifest.update(
            kind="rerank", documents={"min": 5, "max": 5}, text_chars=max(1, total // 6)
        )
        adapter = "openai-rerank"
    elif dataset_type == "random-audio":
        manifest.update(
            kind="audio",
            asset_dir=str(result_dir / "synthetic-assets/audio"),
            audio={"duration_ms": 5000, "sample_rate": 16000},
        )
        adapter = "openai-audio"
    elif dataset_type == "random-mm":
        size = min(
            _positive(synthetic.get("max_image_resolution", 512), "max image resolution"), 2048
        )
        manifest.update(
            kind="image",
            asset_dir=str(result_dir / "synthetic-assets/image"),
            image={"width": size, "height": size},
        )
        fixed = _positive(synthetic.get("output_len", 64), "synthetic output_len")
    else:
        tokenizer_model = str(
            _path(dataset["tokenizer_path"], base_dir) if dataset.get("tokenizer_path") else model
        )
        custom_corpus = None
        if synthetic.get("sample_dist") == "custom":
            if custom_source is None:
                raise ValueError("legacy custom sampling requires a base dataset path")
            input_tokens, custom_corpus = _custom_distribution(
                custom_source,
                tokenizer_model,
                result_dir / "workload-cache",
            )
        else:
            input_tokens = _token_lengths(synthetic, conversation, "input", 1024)
        output_tokens = _token_lengths(synthetic, conversation, "output", 128)
        prefix = _non_negative(synthetic.get("prefix_len", 0), "prefix_len")
        manifest.update(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            shared_prefix_tokens=prefix,
            shared_prefix_count=max(1, _non_negative(synthetic.get("prefix_num", 0), "prefix_num")),
            tokenizer={
                "model": tokenizer_model,
                "revision": "main",
                "trust_remote_code": False,
            },
        )
        corpus = custom_corpus or synthetic.get("base_dataset_path")
        if dataset_type == "shakespeare":
            corpus = dataset.get("dataset_path")
        sources = conversation.get("text_files") or ([corpus] if corpus else [])
        paths = [_path(item, base_dir) for item in sources]
        existing = [path for path in paths if path.is_file()]
        if existing:
            manifest["corpus"] = {
                "path": str(_combined_corpus(existing, result_dir)),
                "chunk_chars": 64 * 1024,
            }
        if (
            dataset_type == "multiturn-synthetic"
            or mode == "multi-turn"
            and conversation.get("synthetic_multi_turn")
        ):
            manifest["conversations"] = {
                "turns": _distribution(conversation.get("num_turns_distribution"), 1),
                "context": "recorded",
                "think_time_ms": 0,
            }
            for source_name, target_name in (
                ("common_prefix_num_tokens_distribution", "common_prefix_tokens"),
                ("prefix_num_tokens_distribution", "conversation_prefix_tokens"),
            ):
                if source_name in conversation:
                    manifest["conversations"][target_name] = _distribution(
                        conversation[source_name], 1
                    )
            builder = "conversation"
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode()).hexdigest()[:16]
    path = result_dir / "workload-cache" / f"legacy-{dataset_type}-{digest}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text(encoding="utf-8") != encoded:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(encoded, encoding="utf-8")
        temporary.replace(path)
    return SyntheticTranslation(path, adapter, builder, fixed)


def _token_lengths(
    synthetic: Mapping[str, Any], conversation: Mapping[str, Any], kind: str, default: int
) -> dict[str, Any]:
    key = "num_tokens_distribution" if kind == "input" else "output_num_tokens_distribution"
    if key in conversation:
        return _distribution(conversation[key], default)
    base = _positive(synthetic.get(f"{kind}_len", default), f"synthetic {kind}_len")
    ratio = float(synthetic.get("range_ratio", 0) or 0)
    if not 0 <= ratio < 1:
        raise ValueError("synthetic range_ratio must be in [0, 1)")
    if ratio:
        return {
            "distribution": "uniform",
            "min": max(1, math.floor(base * (1 - ratio))),
            "max": max(1, math.ceil(base * (1 + ratio))),
        }
    if synthetic.get("base_dataset_path") and synthetic.get("sample_dist", "normal") == "normal":
        return _normal(
            _positive(synthetic.get("mean", base), "synthetic mean"),
            _non_negative(synthetic.get("stddev", 0), "synthetic stddev"),
        )
    return {"distribution": "constant", "value": base}


def _distribution(value: Any, default: int) -> dict[str, Any]:
    if value is None:
        return {"distribution": "constant", "value": default}
    if isinstance(value, (int, float)):
        return {"distribution": "constant", "value": _positive(value, "distribution")}
    if isinstance(value, Mapping):
        kind = str(value.get("kind", value.get("distribution", "constant")))
        if kind == "constant":
            return {
                "distribution": "constant",
                "value": _positive(
                    value.get("value", value.get("constant", default)), "distribution"
                ),
            }
        if kind == "uniform":
            return {
                "distribution": "uniform",
                "min": _positive(value.get("min"), "min"),
                "max": _positive(value.get("max"), "max"),
            }
    text = str(value)
    kind, _, options = text.partition(":")
    fields = dict(item.split("=", 1) for item in options.split(",") if "=" in item)
    if kind == "constant":
        return {
            "distribution": "constant",
            "value": _positive(
                fields.get("value", fields.get("constant", default)), "distribution"
            ),
        }
    if kind == "uniform":
        return {
            "distribution": "uniform",
            "min": _positive(fields.get("min"), "min"),
            "max": _positive(fields.get("max"), "max"),
        }
    if kind == "normal":
        return _normal(
            _positive(fields.get("mean", default), "mean"),
            _non_negative(fields.get("stddev", fields.get("std", 0)), "stddev"),
        )
    raise ValueError(f"unsupported legacy distribution: {value!r}")


def _normal(mean: int, deviation: int) -> dict[str, Any]:
    if not deviation:
        return {"distribution": "constant", "value": mean}
    low, high = max(1, mean - 3 * deviation), mean + 3 * deviation
    step = max(1, (high - low) // 20)
    values = [
        {"value": value, "weight": math.exp(-0.5 * ((value - mean) / deviation) ** 2)}
        for value in range(low, high + 1, step)
    ]
    return {"distribution": "custom", "values": values}


def _custom_distribution(
    source: tuple[Path, str, str, str | None], tokenizer_model: str, work_dir: Path
) -> tuple[dict[str, Any], Path]:
    path, source_format, adapter, recipe = source
    if not path.exists():
        raise ValueError(f"legacy custom base dataset does not exist: {path}")
    work_dir.mkdir(parents=True, exist_ok=True)
    database_file = tempfile.NamedTemporaryFile(
        prefix=".legacy-custom-", suffix=".db", dir=work_dir, delete=False
    )
    database_file.close()
    database = Path(database_file.name)
    corpus_file = tempfile.NamedTemporaryFile(
        prefix=".legacy-custom-corpus-", suffix=".tmp", dir=work_dir, delete=False
    )
    corpus_file.close()
    temporary_corpus = Path(corpus_file.name)
    connection = sqlite3.connect(database)
    counter = None
    digest = hashlib.sha256()
    try:
        connection.execute("CREATE TABLE lengths(value INTEGER PRIMARY KEY, weight INTEGER)")
        with temporary_corpus.open("w", encoding="utf-8") as corpus:
            for known_length, text in _base_prompts(path, source_format, adapter, recipe):
                if known_length is None:
                    if counter is None:
                        counter = _token_counter(tokenizer_model)
                    known_length = counter.count(text)
                length = max(1, int(known_length))
                connection.execute(
                    "INSERT INTO lengths VALUES (?, 1) "
                    "ON CONFLICT(value) DO UPDATE SET weight = weight + 1",
                    (length,),
                )
                encoded = (text + "\n").encode()
                corpus.write(text + "\n")
                digest.update(encoded)
        connection.commit()
        bounds = connection.execute(
            "SELECT MIN(value), MAX(value), COUNT(*) FROM lengths"
        ).fetchone()
        if bounds[0] is None:
            raise ValueError("legacy custom base dataset contains no valid prompts")
        low, high, unique = map(int, bounds)
        width = max(1, math.ceil((high - low + 1) / 512)) if unique > 512 else 1
        rows = connection.execute(
            "SELECT MAX(1, ROUND(SUM(value * weight) * 1.0 / SUM(weight))), "
            "SUM(weight) FROM lengths GROUP BY (value - ?) / ? ORDER BY value",
            (low, width),
        )
        values = [{"value": int(value), "weight": int(weight)} for value, weight in rows]
        distribution = {"distribution": "custom", "values": values}
        encoded_distribution = json.dumps(distribution, separators=(",", ":"))
        if len(encoded_distribution.encode()) > 48 * 1024:
            raise ValueError("legacy custom distribution exceeds the bounded manifest budget")
        corpus_path = work_dir / f"legacy-custom-corpus-{digest.hexdigest()[:16]}.txt"
        if corpus_path.exists():
            temporary_corpus.unlink()
        else:
            temporary_corpus.replace(corpus_path)
        return distribution, corpus_path
    finally:
        connection.close()
        database.unlink(missing_ok=True)
        temporary_corpus.unlink(missing_ok=True)


def _base_prompts(path: Path, source_format: str, adapter: str, recipe: str | None):
    if source_format == "text":
        with path.open("r", encoding="utf-8") as stream:
            for line in stream:
                if text := line.strip():
                    yield None, text
        return
    from types import SimpleNamespace

    from perf_benchmark.datasets.composition import build_normalizer, build_reader

    config = SimpleNamespace(
        adapter=adapter, recipe=recipe, tokenizer=None, fixed_output_tokens=None
    )
    try:
        reader = build_reader(source_format, batch_rows=500)
        normalizer = build_normalizer(config)
    except (KeyError, TypeError) as error:
        raise ValueError(
            f"unsupported legacy custom base dataset mapping: {adapter}/{recipe}"
        ) from error
    for raw in reader.read(path):
        try:
            normalized = normalizer.normalize(raw)
            text = _prompt_text(normalized.input)
        except (TypeError, ValueError):
            continue
        if text:
            yield normalized.expected_input_tokens, text


def _prompt_text(value: Any) -> str:
    prompt = getattr(value, "prompt", None)
    if isinstance(prompt, str):
        return prompt
    messages = getattr(value, "messages", None)
    if messages is None:
        raise ValueError("legacy custom base dataset must contain text prompts")
    return "\n".join(filter(None, (_content_text(message.content) for message in messages)))


def _content_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(map(_content_text, value))
    if isinstance(value, Mapping):
        return _content_text(value.get("text", value.get("content", "")))
    return ""


def _token_counter(model: str):
    from perf_benchmark.datasets.tokenizers import HuggingFaceTokenCounter

    return HuggingFaceTokenCounter(model)


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"legacy {name} must be a table")
    return value


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, (list, tuple)) and value else value


def _positive(value: Any, name: str) -> int:
    result = int(value)
    if result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def _non_negative(value: Any, name: str) -> int:
    result = int(value)
    if result < 0:
        raise ValueError(f"{name} must not be negative")
    return result


def _path(value: Any, base_dir: Path) -> Path:
    path = Path(str(value))
    return path.resolve() if path.is_absolute() else (base_dir / path).resolve()


def _combined_corpus(paths: list[Path], result_dir: Path) -> Path:
    if len(paths) == 1:
        return paths[0]
    digest = hashlib.sha256()
    for path in paths:
        with path.open("rb") as stream:
            while chunk := stream.read(64 * 1024):
                digest.update(chunk)
    output = result_dir / "workload-cache" / f"legacy-corpus-{digest.hexdigest()[:16]}.txt"
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_file():
        return output
    temporary = output.with_suffix(".tmp")
    with temporary.open("wb") as target:
        for path in paths:
            with path.open("rb") as source:
                while chunk := source.read(64 * 1024):
                    target.write(chunk)
            target.write(b"\n")
    temporary.replace(output)
    return output
