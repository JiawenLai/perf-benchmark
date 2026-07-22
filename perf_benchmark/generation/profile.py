from __future__ import annotations

import hashlib
import json
import random
import sqlite3
from collections import Counter
from pathlib import Path

from perf_benchmark.core.models import ChatInput
from perf_benchmark.datasets.pipeline.serde import request_from_json

PROFILE_SCHEMA_VERSION = 1


class _Reservoir:
    def __init__(self, limit: int, seed: int) -> None:
        self.limit = limit
        self.values: list[object] = []
        self.count = 0
        self.rng = random.Random(seed)

    def add(self, value: object) -> None:
        if value is None:
            return
        self.count += 1
        if len(self.values) < self.limit:
            self.values.append(value)
            return
        index = self.rng.randrange(self.count)
        if index < self.limit:
            self.values[index] = value


def build_generation_profile(
    store_uri: str | Path,
    output: str | Path,
    *,
    source: str,
    source_hash: str,
    tokenizer_counter=None,
    max_samples: int = 100_000,
    max_shapes: int = 10_000,
) -> Path:
    if max_samples <= 0 or max_shapes <= 0:
        raise ValueError("profile sample limits must be positive")
    samples = {
        name: _Reservoir(max_samples, 2024 + index)
        for index, name in enumerate(
            ("input_tokens", "output_tokens", "turns", "system_prompt_tokens", "next_turn_added_tokens")
        )
    }
    shapes = _Reservoir(max_shapes, 3031)
    store_path = Path(store_uri).resolve()
    with sqlite3.connect(f"file:{store_path.as_posix()}?mode=ro", uri=True) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            """
            SELECT u.source_rank, u.unit_id, u.kind, u.turn_count,
                   u.input_tokens AS unit_input, u.output_tokens AS unit_output,
                   u.request_json AS unit_request, t.ordinal,
                   t.input_tokens AS turn_input, t.output_tokens AS turn_output,
                   t.request_json AS turn_request
            FROM workload_units u
            LEFT JOIN workload_turns t ON t.unit_id = u.unit_id
            ORDER BY u.source_rank, u.unit_id, t.ordinal
            """
        )
        current_id, current = None, None
        for row in rows:
            if row["unit_id"] != current_id:
                if current is not None:
                    _finish_shape(current, samples, shapes)
                current_id = row["unit_id"]
                current = {
                    "kind": row["kind"],
                    "turns": [],
                    "system_prompt_tokens": None,
                }
            request_json = row["turn_request"] or row["unit_request"]
            request = request_from_json(request_json) if request_json else None
            input_tokens = row["turn_input"] if row["ordinal"] is not None else row["unit_input"]
            output_tokens = row["turn_output"] if row["ordinal"] is not None else row["unit_output"]
            if request is not None:
                input_tokens = input_tokens or request.expected_input_tokens
                output_tokens = output_tokens or request.max_output_tokens
                if not current["turns"] and tokenizer_counter is not None:
                    current["system_prompt_tokens"] = _system_tokens(request, tokenizer_counter)
                new_user_tokens = (
                    _user_tokens(request, tokenizer_counter) if tokenizer_counter is not None else None
                )
            else:
                new_user_tokens = None
            previous = current["turns"][-1] if current["turns"] else None
            added = new_user_tokens or _added_tokens(input_tokens, previous)
            current["turns"].append(
                {
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "added_input_tokens": added,
                }
            )
        if current is not None:
            _finish_shape(current, samples, shapes)
    distributions = {}
    for name, item in samples.items():
        if not item.values:
            continue
        distribution = _empirical(
            item.values,
            minimum=0 if name == "system_prompt_tokens" else 1,
        )
        if distribution["values"]:
            distributions[name] = distribution
    profile = {
        "schema_version": PROFILE_SCHEMA_VERSION,
        "source": {"uri": source, "hash": source_hash},
        "tokenizer": _counter_manifest(tokenizer_counter),
        "distributions": distributions,
        "conversation_shapes": _shape_values(shapes.values),
        "sample_counts": {name: item.count for name, item in samples.items()},
    }
    destination = Path(output).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)
    return destination


def load_generation_profile(path: str | Path) -> dict:
    source = Path(path)
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read generation profile {source}: {error}") from error
    if not isinstance(value, dict) or value.get("schema_version") != PROFILE_SCHEMA_VERSION:
        raise ValueError(f"unsupported generation profile schema: {source}")
    if not isinstance(value.get("distributions"), dict):
        raise ValueError(f"generation profile distributions must be an object: {source}")
    _validate_distributions(value["distributions"], source)
    _validate_shapes(value.get("conversation_shapes"), source)
    return value


def profile_fingerprint(profile: dict) -> str:
    payload = json.dumps(profile, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _finish_shape(current, samples, shapes) -> None:
    turns = [item for item in current["turns"] if item["input_tokens"] or item["output_tokens"]]
    if not turns:
        return
    for turn in turns:
        samples["input_tokens"].add(turn["input_tokens"])
        samples["output_tokens"].add(turn["output_tokens"])
    if current["kind"] != "conversation":
        return
    samples["turns"].add(len(turns))
    samples["system_prompt_tokens"].add(current["system_prompt_tokens"])
    for turn in turns[1:]:
        samples["next_turn_added_tokens"].add(turn["added_input_tokens"])
    shapes.add({"system_prompt_tokens": current["system_prompt_tokens"], "turns": turns})


def _added_tokens(input_tokens, previous) -> int | None:
    if input_tokens is None:
        return None
    if previous is None or previous["input_tokens"] is None:
        return max(1, int(input_tokens))
    output = previous["output_tokens"] or 0
    return max(1, int(input_tokens) - int(previous["input_tokens"]) - int(output))


def _system_tokens(request, counter) -> int | None:
    if not isinstance(request.input, ChatInput):
        return None
    text = "\n".join(
        _content_text(message.content) for message in request.input.messages if message.role == "system"
    )
    return counter.count(text) if text else 0


def _user_tokens(request, counter) -> int | None:
    if not isinstance(request.input, ChatInput):
        return None
    text = next(
        (
            _content_text(message.content)
            for message in reversed(request.input.messages)
            if message.role == "user"
        ),
        "",
    )
    return counter.count(text) if text else None


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(item.get("text", "")) for item in content if isinstance(item, dict)
        )
    return "" if content is None else str(content)


def _empirical(values: list[object], *, minimum: int) -> dict:
    counts = Counter(
        int(value)
        for value in values
        if value is not None and int(value) >= minimum
    )
    return {
        "distribution": "empirical",
        "values": [{"value": value, "weight": count} for value, count in sorted(counts.items())],
    }


def _shape_values(values: list[object]) -> list[dict]:
    encoded = Counter(json.dumps(value, sort_keys=True, separators=(",", ":")) for value in values)
    return [
        {"weight": count, "shape": json.loads(value)}
        for value, count in sorted(encoded.items())
    ]


def _counter_manifest(counter) -> dict | None:
    if counter is None:
        return None
    return {
        "name": counter.name,
        "version": counter.version,
        "fingerprint": getattr(counter, "fingerprint", ""),
    }


def _validate_distributions(distributions: dict, source: Path) -> None:
    from perf_benchmark.generation.distributions import integer_distribution

    supported = {
        "input_tokens",
        "output_tokens",
        "turns",
        "system_prompt_tokens",
        "next_turn_added_tokens",
    }
    for name, config in distributions.items():
        if name not in supported:
            raise ValueError(f"unsupported generation profile distribution {name!r}: {source}")
        try:
            integer_distribution(
                config,
                name,
                minimum_allowed=0 if name == "system_prompt_tokens" else 1,
            )
        except ValueError as error:
            raise ValueError(f"invalid generation profile {source}: {error}") from error


def _validate_shapes(value: object, source: Path) -> None:
    if not isinstance(value, list):
        raise ValueError(f"generation profile conversation_shapes must be a list: {source}")
    for index, item in enumerate(value):
        field = f"conversation_shapes[{index}]"
        if not isinstance(item, dict):
            raise ValueError(f"generation profile {field} must be an object: {source}")
        weight = item.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight <= 0:
            raise ValueError(f"generation profile {field}.weight must be positive: {source}")
        shape = item.get("shape")
        if not isinstance(shape, dict) or not isinstance(shape.get("turns"), list):
            raise ValueError(f"generation profile {field}.shape.turns must be a list: {source}")
        if not shape["turns"]:
            raise ValueError(f"generation profile {field}.shape.turns must not be empty: {source}")
        system_tokens = shape.get("system_prompt_tokens")
        if system_tokens is not None:
            _profile_integer(system_tokens, f"{field}.shape.system_prompt_tokens", source, 0)
        for turn_index, turn in enumerate(shape["turns"]):
            turn_field = f"{field}.shape.turns[{turn_index}]"
            if not isinstance(turn, dict):
                raise ValueError(f"generation profile {turn_field} must be an object: {source}")
            for name in ("input_tokens", "output_tokens", "added_input_tokens"):
                token_count = turn.get(name)
                if token_count is not None:
                    _profile_integer(token_count, f"{turn_field}.{name}", source, 1)


def _profile_integer(value: object, field: str, source: Path, minimum: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ValueError(
            f"generation profile {field} must be an integer >= {minimum}: {source}"
        )
