from __future__ import annotations

import json
import random
from dataclasses import dataclass
from enum import Enum
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Iterator

from perf_benchmark.datasets.io.readers import DatasetReadError, RawRecord, _manifest_text


class _TokenDistributionKind(str, Enum):
    CONSTANT = "constant"
    UNIFORM = "uniform"
    CUSTOM = "custom"


class SyntheticTokenReader:
    name = "synthetic-token"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(self, *, loader=None, backend_version: str | None = None) -> None:
        self._loader = loader
        if backend_version is None:
            try:
                backend_version = version("transformers")
            except PackageNotFoundError:
                backend_version = "injected"
        self.version = f"2:{backend_version}"
        self.generated_count = 0

    def prepare_source(self, source: str | Path) -> None:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        if manifest.get("kind") in {"image", "audio"}:
            from perf_benchmark.datasets.io.synthetic_assets import prepare_assets

            prepare_assets(manifest, path)

    def source_dependencies(self, source: str | Path) -> tuple[Path, ...]:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        corpus = manifest.get("corpus")
        if corpus is None:
            return ()
        if not isinstance(corpus, dict):
            raise DatasetReadError("synthetic corpus must be an object")
        return (_referenced_path(path, corpus, "path"),)

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        manifest = _small_json_object(path, self._MAX_MANIFEST_BYTES)
        count = _integer_field(manifest, "count", minimum=1)
        seed = _integer_field(manifest, "seed")
        kind = manifest.get("kind", "chat")
        if kind != "chat":
            from perf_benchmark.datasets.io.synthetic_assets import ASSET_KINDS, read_assets

            if kind not in ASSET_KINDS:
                raise DatasetReadError(f"unsupported synthetic kind: {kind!r}")
            self.generated_count = 0
            for record in read_assets(manifest, path):
                self.generated_count += 1
                yield record
            return
        input_distribution = _token_distribution(manifest, "input_tokens")
        output_distribution = _token_distribution(manifest, "output_tokens")
        prefix_length = _integer_field(manifest, "shared_prefix_tokens", minimum=0)
        if prefix_length > input_distribution.minimum:
            raise DatasetReadError("shared_prefix_tokens must not exceed minimum input tokens")
        tokenizer_config = manifest.get("tokenizer")
        if not isinstance(tokenizer_config, dict):
            raise DatasetReadError("synthetic tokenizer must be an object")
        model = _manifest_text(tokenizer_config, "model")
        revision = _manifest_text(tokenizer_config, "revision")
        trust_remote_code = tokenizer_config.get("trust_remote_code", False)
        if not isinstance(trust_remote_code, bool):
            raise DatasetReadError("trust_remote_code must be boolean")
        tokenizer = (self._loader or _synthetic_tokenizer_loader())(
            model, revision=revision, trust_remote_code=trust_remote_code
        )
        prohibited = set(tokenizer.all_special_ids)
        allowed = tuple(token for token in range(tokenizer.vocab_size) if token not in prohibited)
        if not allowed:
            raise DatasetReadError("tokenizer has no non-special tokens")
        rng = random.Random(seed)
        corpus_config = manifest.get("corpus")
        corpus = (
            None
            if corpus_config is None
            else _CorpusTokens.from_manifest(path, corpus_config, tokenizer, prohibited)
        )
        prefix_count = (
            _integer_field(manifest, "shared_prefix_count", minimum=1)
            if "shared_prefix_count" in manifest
            else 1
        )
        prefixes = tuple(
            corpus.take(prefix_length)
            if corpus is not None
            else [rng.choice(allowed) for _ in range(prefix_length)]
            for _ in range(prefix_count)
        )
        self.generated_count = 0
        conversations = manifest.get("conversations")
        if conversations is not None:
            yield from self._read_conversations(
                path,
                model,
                revision,
                count,
                conversations,
                input_distribution,
                output_distribution,
                tokenizer,
                allowed,
                rng,
                prefixes,
                corpus,
            )
            return
        for index in range(count):
            target_input = input_distribution.sample(rng)
            prompt, actual_input = _synthetic_text(
                tokenizer, target_input, prefixes[index % prefix_count], allowed, rng, corpus
            )
            output_tokens = output_distribution.sample(rng)
            self.generated_count += 1
            yield RawRecord(
                {
                    "id": f"synthetic-{index}",
                    "messages": [{"role": "user", "content": prompt}],
                    "usage": {
                        "prompt_tokens": actual_input,
                        "completion_tokens": output_tokens,
                    },
                },
                f"synthetic://{model}@{revision}#row-{index + 1}",
            )

    def _read_conversations(
        self,
        source,
        model,
        revision,
        count,
        config,
        input_distribution,
        output_distribution,
        tokenizer,
        allowed,
        rng,
        prefixes,
        corpus,
    ):
        if not isinstance(config, dict):
            raise DatasetReadError("conversations must be an object")
        turns = _token_distribution({"turns": config.get("turns")}, "turns")
        common_prefix = _optional_distribution(config, "common_prefix_tokens")
        conversation_prefix = _optional_distribution(config, "conversation_prefix_tokens")
        context = config.get("context", "recorded")
        if context not in {"recorded", "incremental"}:
            raise DatasetReadError("conversation context must be recorded or incremental")
        recorded = context == "recorded"
        think_time_ms = config.get("think_time_ms", 0)
        if (
            isinstance(think_time_ms, bool)
            or not isinstance(think_time_ms, (int, float))
            or think_time_ms < 0
        ):
            raise DatasetReadError("think_time_ms must be non-negative")
        shared = (
            []
            if common_prefix is None
            else [rng.choice(allowed) for _ in range(common_prefix.sample(rng))]
        )
        for conversation_index in range(count):
            extra = 0 if conversation_prefix is None else conversation_prefix.sample(rng)
            prefix = [
                *shared,
                *prefixes[conversation_index % len(prefixes)],
                *(rng.choice(allowed) for _ in range(extra)),
            ]
            history: list[dict[str, str]] = []
            history_tokens = 0
            created = float(conversation_index * 1000)
            for turn_index in range(turns.sample(rng)):
                input_target = input_distribution.sample(rng)
                prompt, input_tokens = _synthetic_text(
                    tokenizer, input_target, prefix, allowed, rng, corpus
                )
                user = {"role": "user", "content": prompt}
                messages = [*history, user] if recorded else [user]
                output_target = output_distribution.sample(rng)
                output, output_tokens = _synthetic_text(
                    tokenizer, output_target, (), allowed, rng, corpus
                )
                completed = created + 0.01
                self.generated_count += 1
                yield RawRecord(
                    {
                        "id": f"synthetic-c{conversation_index}-t{turn_index}",
                        "conversation_id": f"synthetic-c{conversation_index}",
                        "token_name": f"synthetic-user-{conversation_index}",
                        "created": created,
                        "completed": completed,
                        "messages": messages,
                        "usage": {
                            "prompt_tokens": input_tokens + (history_tokens if recorded else 0),
                            "completion_tokens": output_target,
                        },
                    },
                    f"synthetic://{model}@{revision}#conversation-"
                    f"{conversation_index + 1}/turn-{turn_index + 1}",
                )
                history.extend((user, {"role": "assistant", "content": output}))
                history_tokens += input_tokens + output_tokens
                created = completed + float(think_time_ms) / 1000


@dataclass(frozen=True, slots=True)
class _TokenDistribution:
    kind: _TokenDistributionKind
    minimum: int
    maximum: int
    values: tuple[int, ...] = ()
    weights: tuple[float, ...] = ()

    def sample(self, rng: random.Random) -> int:
        if self.kind is _TokenDistributionKind.CONSTANT:
            return self.minimum
        if self.kind is _TokenDistributionKind.CUSTOM:
            return rng.choices(self.values, weights=self.weights, k=1)[0]
        return rng.randint(self.minimum, self.maximum)


class _CorpusTokens:
    def __init__(self, path: Path, chunk_chars: int, tokenizer, prohibited) -> None:
        self.path = path
        self.chunk_chars = chunk_chars
        self.tokenizer = tokenizer
        self.prohibited = prohibited
        self.tokens = self._cycle()

    @classmethod
    def from_manifest(cls, source: Path, config, tokenizer, prohibited):
        if not isinstance(config, dict):
            raise DatasetReadError("synthetic corpus must be an object")
        path = _referenced_path(source, config, "path")
        chunk_chars = config.get("chunk_chars", 64 * 1024)
        if isinstance(chunk_chars, bool) or not isinstance(chunk_chars, int) or chunk_chars <= 0:
            raise DatasetReadError("corpus chunk_chars must be a positive integer")
        return cls(path, chunk_chars, tokenizer, prohibited)

    def take(self, count: int) -> list[int]:
        return [next(self.tokens) for _ in range(count)]

    def _cycle(self):
        while True:
            found = False
            with self.path.open("r", encoding="utf-8") as stream:
                while chunk := stream.read(self.chunk_chars):
                    for token in self.tokenizer.encode(chunk, add_special_tokens=False):
                        if token not in self.prohibited:
                            found = True
                            yield token
            if not found:
                raise DatasetReadError("synthetic corpus contains no usable tokens")


def _synthetic_tokenizer_loader():
    try:
        from transformers import AutoTokenizer
    except ImportError as error:
        raise RuntimeError("synthetic token sources require the tokenizers extra") from error
    return AutoTokenizer.from_pretrained


def _small_json_object(path: Path, max_bytes: int) -> dict:
    if path.stat().st_size > max_bytes:
        raise DatasetReadError(f"source manifest is too large: {path}")
    try:
        with path.open("r", encoding="utf-8") as stream:
            value = json.load(stream)
    except json.JSONDecodeError as error:
        raise DatasetReadError(f"failed to decode source manifest {path}") from error
    if not isinstance(value, dict):
        raise DatasetReadError("source manifest must be an object")
    return value


def _token_distribution(manifest: dict, field: str) -> _TokenDistribution:
    value = manifest.get(field)
    if not isinstance(value, dict):
        raise DatasetReadError(f"{field} must be an object")
    kind = value.get("distribution", "uniform")
    if kind == "uniform":
        minimum = _integer_field(value, "min", minimum=1)
        maximum = _integer_field(value, "max", minimum=1)
        if maximum < minimum:
            raise DatasetReadError(f"{field}.max must not be below min")
        return _TokenDistribution(_TokenDistributionKind.UNIFORM, minimum, maximum)
    if kind == "constant":
        constant = _integer_field(value, "value", minimum=1)
        return _TokenDistribution(_TokenDistributionKind.CONSTANT, constant, constant)
    if kind != "custom":
        raise DatasetReadError(f"unsupported {field} distribution: {kind!r}")
    items = value.get("values")
    if not isinstance(items, list) or not items:
        raise DatasetReadError(f"{field}.values must be a non-empty list")
    values, weights = [], []
    for item in items:
        if not isinstance(item, dict):
            raise DatasetReadError(f"{field}.values items must be objects")
        sample, weight = _integer_field(item, "value", minimum=1), item.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight <= 0:
            raise DatasetReadError(f"{field} custom weights must be positive numbers")
        values.append(sample)
        weights.append(float(weight))
    return _TokenDistribution(
        _TokenDistributionKind.CUSTOM,
        min(values),
        max(values),
        tuple(values),
        tuple(weights),
    )


def _optional_distribution(config: dict, field: str) -> _TokenDistribution | None:
    return _token_distribution({field: config[field]}, field) if field in config else None


def _referenced_path(source: Path, config: dict, field: str) -> Path:
    value = config.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(f"{field} must be non-empty text")
    path = Path(value)
    resolved = path.resolve() if path.is_absolute() else (source.parent / path).resolve()
    if not resolved.is_file():
        raise DatasetReadError(f"referenced file does not exist: {resolved}")
    return resolved


def _integer_field(value: dict, field: str, *, minimum: int | None = None) -> int:
    result = value.get(field)
    if isinstance(result, bool) or not isinstance(result, int):
        raise DatasetReadError(f"{field} must be an integer")
    if minimum is not None and result < minimum:
        requirement = "positive" if minimum else "non-negative"
        raise DatasetReadError(f"{field} must be {requirement}")
    return result


def _exact_prompt(tokenizer, token_ids, target, allowed, rng):
    adjusted, encoded = list(token_ids), []
    for attempt in range(11):
        prompt = tokenizer.decode(adjusted)
        encoded = list(tokenizer.encode(prompt, add_special_tokens=False))
        if len(encoded) == target or attempt == 10:
            break
        if len(encoded) < target:
            encoded.extend(rng.choice(allowed) for _ in range(target - len(encoded)))
        adjusted = encoded[:target]
    return prompt, len(encoded)


def _synthetic_text(tokenizer, target, prefix, allowed, rng, corpus):
    body_length = target - len(prefix)
    body = (
        corpus.take(body_length)
        if corpus is not None
        else [rng.choice(allowed) for _ in range(body_length)]
    )
    return _exact_prompt(tokenizer, [*prefix, *body], target, allowed, rng)
