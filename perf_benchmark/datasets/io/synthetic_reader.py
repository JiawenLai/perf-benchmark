from __future__ import annotations

import random
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Iterator

from perf_benchmark.datasets.io.readers import (
    DatasetReadError,
    RawRecord,
    _manifest_text,
    _read_json_object,
)
from perf_benchmark.datasets.io.source_tokens import SourceTokenStream
from perf_benchmark.datasets.io.empirical import learn_empirical_profile
from perf_benchmark.generation.distributions import IntegerDistribution, integer_distribution


class SyntheticTokenReader:
    name = "synthetic-token"
    _MAX_MANIFEST_BYTES = 64 * 1024

    def __init__(
        self,
        *,
        loader=None,
        backend_version: str | None = None,
        tokenizer_path: str | Path | None = None,
        trust_remote_code: bool = False,
        tokenizer_fingerprint: str = "",
    ) -> None:
        self._loader = loader
        self._tokenizer_path = None if tokenizer_path is None else str(tokenizer_path)
        self._trust_remote_code = trust_remote_code
        self._tokenizer_fingerprint = tokenizer_fingerprint
        if backend_version is None:
            try:
                backend_version = version("transformers")
            except PackageNotFoundError:
                backend_version = "injected"
        self.version = f"2:{backend_version}"
        self.generated_count = 0
        self._empirical_facts: dict[Path, dict[str, int]] = {}

    def fingerprint(self) -> dict[str, object]:
        return {
            "tokenizer_path": self._tokenizer_path,
            "tokenizer_fingerprint": self._tokenizer_fingerprint,
            "trust_remote_code": self._trust_remote_code,
        }

    def prepare_source(self, source: str | Path) -> None:
        path = Path(source)
        manifest = _read_json_object(path, self._MAX_MANIFEST_BYTES, "source")
        if manifest.get("kind") in {"image", "audio"}:
            from perf_benchmark.datasets.io.synthetic_assets import prepare_assets

            prepare_assets(manifest, path)

    def source_dependencies(self, source: str | Path) -> tuple[Path, ...]:
        path = Path(source)
        manifest = _read_json_object(path, self._MAX_MANIFEST_BYTES, "source")
        _reject_profile_contract(manifest)
        dependencies = []
        for field in ("corpus", "profile"):
            value = manifest.get(field)
            if value is None:
                continue
            if not isinstance(value, dict):
                raise DatasetReadError(f"synthetic {field} must be an object")
            dependencies.append(_referenced_path(path, value, "path"))
        return tuple(dependencies)

    def source_provenance(self, source: str | Path) -> dict[str, object]:
        manifest = _read_json_object(Path(source), self._MAX_MANIFEST_BYTES, "source")
        corpus = manifest.get("corpus")
        empirical = manifest.get("kind") == "empirical"
        return {
            "kind": "generated-dataset",
            "generation_mode": (
                "empirical"
                if empirical
                else "token-corpus" if corpus is not None else "explicit-synthetic"
            ),
            "generation_version": self.version,
            "seed": manifest.get("seed"),
            "tokenizer_fingerprint": self._tokenizer_fingerprint,
            "source_token_stream_version": (
                SourceTokenStream.version if corpus is not None else None
            ),
            **self._empirical_facts.get(Path(source).resolve(), {}),
        }

    def read(self, source: str | Path) -> Iterator[RawRecord]:
        path = Path(source)
        manifest = _read_json_object(path, self._MAX_MANIFEST_BYTES, "source")
        _reject_profile_contract(manifest)
        count = _integer_field(manifest, "count", minimum=1)
        seed = _integer_field(manifest, "seed")
        kind = manifest.get("kind", "chat")
        if kind == "empirical":
            yield from self._read_empirical(path, manifest, count, seed)
            return
        if kind != "chat":
            from perf_benchmark.datasets.io.synthetic_assets import ASSET_KINDS, read_assets

            if kind not in ASSET_KINDS:
                raise DatasetReadError(f"unsupported synthetic kind: {kind!r}")
            self.generated_count = 0
            for record in read_assets(manifest, path):
                self.generated_count += 1
                yield record
            return
        conversations = manifest.get("conversations")
        input_distribution = _distribution(manifest, "input_tokens")
        output_distribution = _distribution(manifest, "output_tokens")
        prefix_length = _integer_field(manifest, "shared_prefix_tokens", minimum=0, default=0)
        if input_distribution is not None and prefix_length > input_distribution.minimum:
            raise DatasetReadError("shared_prefix_tokens must not exceed minimum input tokens")
        tokenizer_config = manifest.get("tokenizer") or {}
        model = (
            tokenizer_config.get("model", "local")
            if isinstance(tokenizer_config, dict)
            else "local"
        )
        revision = (
            tokenizer_config.get("revision", "local")
            if isinstance(tokenizer_config, dict)
            else "local"
        )
        tokenizer = self._load_tokenizer(tokenizer_config)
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
        if conversations is not None:
            assert input_distribution is not None and output_distribution is not None
            yield from self._read_conversations(
                manifest,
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
        assert input_distribution is not None and output_distribution is not None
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

    def _read_empirical(self, path: Path, manifest: dict, count: int, seed: int):
        config = manifest.get("profile")
        if not isinstance(config, dict):
            raise DatasetReadError("empirical profile must be an object")
        source = _referenced_path(path, config, "path")
        sample_limit = _integer_field(manifest, "sample_limit", minimum=1, default=512)
        max_turns = _integer_field(manifest, "max_turns", minimum=1, default=32)
        tokenizer = self._load_tokenizer(manifest.get("tokenizer") or {})
        prohibited = set(tokenizer.all_special_ids)
        allowed = tuple(
            token for token in range(tokenizer.vocab_size) if token not in prohibited
        )
        if not allowed:
            raise DatasetReadError("tokenizer has no non-special tokens")
        profile = learn_empirical_profile(
            source,
            tokenizer,
            prohibited,
            sample_limit=sample_limit,
            max_turns=max_turns,
            seed=seed,
        )
        self._empirical_facts[path.resolve()] = profile.facts()
        rng = random.Random(seed)
        self.generated_count = 0
        for conversation_index in range(count):
            sampled = profile.sessions[rng.randrange(len(profile.sessions))]
            history: list[dict] = []
            history_tokens = 0
            created = float(conversation_index * 1000)
            for turn_index, turn in enumerate(sampled.turns):
                added_tokens = max(0, turn.input_tokens - history_tokens)
                prompt, prompt_tokens = _synthetic_text(
                    tokenizer, added_tokens, (), allowed, rng, None
                )
                output, output_tokens = _synthetic_text(
                    tokenizer, turn.output_tokens, (), allowed, rng, None
                )
                user = {"role": "user", "content": prompt}
                messages = [*history, user]
                completed = created + 0.01
                self.generated_count += 1
                yield RawRecord(
                    {
                        "id": f"empirical-c{conversation_index}-t{turn_index}",
                        "conversation_id": f"empirical-c{conversation_index}",
                        "token_name": f"empirical-user-{conversation_index}",
                        "created": created,
                        "completed": completed,
                        "messages": messages,
                        "usage": {
                            "prompt_tokens": history_tokens + prompt_tokens,
                            "completion_tokens": output_tokens,
                        },
                    },
                    f"empirical://session-{conversation_index + 1}/turn-{turn_index + 1}",
                )
                history.extend((user, {"role": "assistant", "content": output}))
                history_tokens += prompt_tokens + output_tokens
                created = completed

    def _load_tokenizer(self, tokenizer_config):
        loader = self._loader or _synthetic_tokenizer_loader()
        if self._tokenizer_path is not None:
            return loader(
                self._tokenizer_path,
                trust_remote_code=self._trust_remote_code,
                local_files_only=True,
            )
        if not isinstance(tokenizer_config, dict):
            raise DatasetReadError("synthetic tokenizer must be an object")
        model = _manifest_text(tokenizer_config, "model")
        revision = _manifest_text(tokenizer_config, "revision")
        trust_remote_code = tokenizer_config.get("trust_remote_code", False)
        if not isinstance(trust_remote_code, bool):
            raise DatasetReadError("trust_remote_code must be boolean")
        return loader(
            model, revision=revision, trust_remote_code=trust_remote_code
        )

    def _read_conversations(
        self,
        manifest,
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
        turns = _conversation_distribution(manifest, config, "turns")
        if turns is None:
            raise DatasetReadError("conversations.turns must be configured")
        next_turn = _conversation_distribution(
            manifest,
            config,
            "next_turn_added_tokens",
        )
        system_prompt = _conversation_distribution(
            manifest,
            config,
            "system_prompt_tokens",
            minimum_allowed=0,
        )
        common_prefix = _optional_distribution(config, "common_prefix_tokens")
        conversation_prefix = _optional_distribution(config, "conversation_prefix_tokens")
        recorded, think_time_s = _conversation_options(config)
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
            system_tokens = 0 if system_prompt is None else system_prompt.sample(rng)
            system_message, history, history_tokens = _conversation_state(
                tokenizer, system_tokens, recorded, allowed, rng, corpus
            )
            created = float(conversation_index * 1000)
            for turn_index in range(turns.sample(rng)):
                input_target = (
                    input_distribution.sample(rng)
                    if turn_index == 0 or next_turn is None
                    else next_turn.sample(rng)
                )
                _validate_prefix_target(prefixes, input_target)
                prompt, input_tokens = _synthetic_text(
                    tokenizer, input_target, prefix, allowed, rng, corpus
                )
                user = {"role": "user", "content": prompt}
                messages = [*history, user] if recorded else (
                    [system_message, user]
                    if turn_index == 0 and system_message is not None
                    else [user]
                )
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
                            "prompt_tokens": input_tokens
                            + (
                                history_tokens
                                if recorded
                                else system_tokens if turn_index == 0 else 0
                            ),
                            "completion_tokens": output_target,
                        },
                    },
                    f"synthetic://{model}@{revision}#conversation-"
                    f"{conversation_index + 1}/turn-{turn_index + 1}",
                )
                history.extend((user, {"role": "assistant", "content": output}))
                history_tokens += input_tokens + output_tokens
                created = completed + think_time_s


class _CorpusTokens:
    def __init__(self, path: Path, chunk_chars: int, tokenizer, prohibited) -> None:
        self.path = path
        self.chunk_chars = chunk_chars
        self.tokenizer = tokenizer
        self.prohibited = prohibited
        self.tokens = (
            self._cycle_text_file()
            if path.suffix.lower() == ".txt"
            else iter(SourceTokenStream(path, tokenizer, prohibited))
        )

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

    def _cycle_text_file(self):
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


def _conversation_options(config: dict) -> tuple[bool, float]:
    context = config.get("context", "recorded")
    if context not in {"recorded", "incremental"}:
        raise DatasetReadError("conversation context must be recorded or incremental")
    think_time_ms = config.get("think_time_ms", 0)
    if (
        isinstance(think_time_ms, bool)
        or not isinstance(think_time_ms, (int, float))
        or think_time_ms < 0
    ):
        raise DatasetReadError("think_time_ms must be non-negative")
    return context == "recorded", float(think_time_ms) / 1000


def _conversation_state(tokenizer, system_tokens, recorded, allowed, rng, corpus):
    system = (
        _synthetic_text(tokenizer, system_tokens, (), allowed, rng, corpus)[0]
        if system_tokens
        else None
    )
    system_message = None if system is None else {"role": "system", "content": system}
    history = [system_message] if system_message is not None and recorded else []
    return system_message, history, system_tokens if history else 0


def _distribution(
    manifest: dict,
    field: str,
    minimum_allowed: int = 1,
) -> IntegerDistribution:
    value = manifest.get(field)
    if value is None:
        raise DatasetReadError(f"{field} must be configured")
    return _parsed_distribution(value, field, minimum_allowed)


def _optional_distribution(
    config: dict,
    field: str,
    *,
    minimum_allowed: int = 1,
) -> IntegerDistribution | None:
    if field not in config:
        return None
    return _parsed_distribution(config[field], field, minimum_allowed)


def _conversation_distribution(
    manifest: dict,
    conversations: dict,
    field: str,
    *,
    minimum_allowed: int = 1,
) -> IntegerDistribution | None:
    if field in conversations:
        return _optional_distribution(
            conversations,
            field,
            minimum_allowed=minimum_allowed,
        )
    if field in manifest:
        return _optional_distribution(manifest, field, minimum_allowed=minimum_allowed)
    return None


def _parsed_distribution(value, field: str, minimum_allowed: int) -> IntegerDistribution:
    try:
        return integer_distribution(value, field, minimum_allowed=minimum_allowed)
    except ValueError as error:
        raise DatasetReadError(str(error)) from error


def _reject_profile_contract(manifest: dict) -> None:
    conversations = manifest.get("conversations")
    if ("profile" in manifest and manifest.get("kind") != "empirical") or (
        isinstance(conversations, dict) and conversations.get("source") == "profile"
    ):
        raise DatasetReadError(
            "generation profiles are not supported; configure explicit synthetic distributions"
        )


def _validate_prefix_target(prefixes: tuple[list[int], ...], target: int) -> None:
    if prefixes and max(map(len, prefixes)) > target:
        raise DatasetReadError(
            "shared_prefix_tokens must not exceed generated user input tokens"
        )


def _referenced_path(source: Path, config: dict, field: str) -> Path:
    value = config.get(field)
    if not isinstance(value, str) or not value:
        raise DatasetReadError(f"{field} must be non-empty text")
    path = Path(value)
    resolved = path.resolve() if path.is_absolute() else (source.parent / path).resolve()
    if not resolved.exists() or not (resolved.is_file() or resolved.is_dir()):
        raise DatasetReadError(f"referenced file does not exist: {resolved}")
    return resolved


def _integer_field(
    value: dict,
    field: str,
    *,
    minimum: int | None = None,
    default: int | None = None,
) -> int:
    result = value.get(field, default)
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
