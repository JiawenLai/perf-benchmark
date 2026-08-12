from __future__ import annotations

import hashlib
import os
import random
import sqlite3
import tempfile
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from perf_benchmark.core.models import ChatInput, CompletionInput, EmbeddingInput, Message, RerankInput, TextPart
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
    record_from_json,
    record_to_json,
)


_WORKER_TOKENIZER = None
_WORKER_GENERATION = None
_WORKER_GLOBAL_SEED = None
_WORKER_CONTEXT = None


def generate_tokenizer_random_records(
    route, tokenizer, *, global_seed: int
) -> Iterator[CanonicalWorkloadRecord]:
    batches = _ordinal_batches(route.generation.count)
    workers = _bounded_worker_count(route)
    for records in ordered_parallel_batches(
        batches,
        _tokenizer_random_batch,
        workers=workers,
        max_in_flight=max(1, workers * 2),
        initializer=_initialize_generation_worker,
        initargs=(tokenizer, route.generation, global_seed, None),
    ):
        yield from (record_from_json(record) for record in records)


def _generate_tokenizer_ordinals(
    config, tokenizer, ordinals, *, global_seed: int
) -> Iterator[CanonicalWorkloadRecord]:
    session_config = getattr(config, "session", None)
    for unit_ordinal in ordinals:
        unit_turns = (
            1
            if session_config is None
            else _sample(
                session_config.turns,
                _rng(global_seed, "tokenizer-random", unit_ordinal, "session-turn-count"),
            )
        )
        for turn_ordinal in range(unit_turns):
            input_count = _sample(
                config.input_tokens,
                _rng(
                    global_seed,
                    "tokenizer-random",
                    unit_ordinal,
                    "input-token-count",
                    turn_ordinal,
                ),
            )
            model_input = _model_input(
                config.input_kind,
                _token_text(
                    tokenizer,
                    input_count,
                    _rng(
                        global_seed,
                        "tokenizer-random",
                        unit_ordinal,
                        "input-token-values",
                        turn_ordinal,
                    ),
                ),
            )
            observed = len(tokenizer.encode(_input_text(model_input), add_special_tokens=False))
            if observed != input_count:
                raise ValueError(
                    f"tokenizer generated {observed} input tokens for requested {input_count}"
                )
            output_limit = (
                None
                if config.requested_output_tokens is None
                else _sample(
                    config.requested_output_tokens,
                    _rng(
                        global_seed,
                        "tokenizer-random",
                        unit_ordinal,
                        "requested-output-token-count",
                        turn_ordinal,
                    ),
                )
            )
            generated_session = session_config is not None
            sequence_id = f"generated-session-{unit_ordinal}"
            request_id = (
                f"{sequence_id}:{turn_ordinal}"
                if generated_session
                else f"generated-{unit_ordinal}"
            )
            yield CanonicalWorkloadRecord(
                source_request_id=request_id,
                request_projection_id=None if generated_session else request_id,
                model_input=model_input,
                input_kind=config.input_kind,
                source_order=unit_ordinal * 1_000_000 + turn_ordinal,
                conversation_key=(
                    sequence_id if generated_session else None
                ),
                session_key=sequence_id if generated_session else None,
                turn_ordinal=turn_ordinal if generated_session else None,
                historical_usage=HistoricalTokenUsage(),
                prepared_input_token_count=observed,
                requested_output_limit=output_limit,
                generated_session=generated_session,
                metadata={"generation_mode": "tokenizer-random", "ordinal": unit_ordinal},
            )


def extract_canonical_text(record: CanonicalWorkloadRecord) -> str:
    """Extract ordered textual model input without consulting source or protocol fields."""
    value = record.model_input
    if isinstance(value, ChatInput):
        parts = []
        for message in value.messages:
            content = message.content
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, tuple):
                parts.extend(part.text for part in content if isinstance(part, TextPart))
        return " ".join(part for part in parts if part)
    if isinstance(value, CompletionInput):
        return value.prompt
    if isinstance(value, EmbeddingInput):
        return " ".join(value.texts)
    if isinstance(value, RerankInput):
        return " ".join((value.query, *value.documents))
    return ""


def generate_text_token_records(
    route, records, tokenizer, *, global_seed: int
) -> Iterator[CanonicalWorkloadRecord]:
    corpus_path, token_count = _spool_canonical_tokens(records, tokenizer)
    try:
        workers = _bounded_worker_count(route)
        for generated in ordered_parallel_batches(
            _ordinal_batches(route.generation.count),
            _text_token_batch,
            workers=workers,
            max_in_flight=max(1, workers * 2),
            initializer=_initialize_generation_worker,
            initargs=(
                tokenizer,
                route.generation,
                global_seed,
                (str(corpus_path), token_count),
            ),
        ):
            yield from (record_from_json(record) for record in generated)
    finally:
        corpus_path.unlink(missing_ok=True)


def generate_empirical_records(
    route, model, tokenizer, *, global_seed: int
) -> Iterator[CanonicalWorkloadRecord]:
    workers = _bounded_worker_count(route)
    for generated in ordered_parallel_batches(
        _ordinal_batches(route.generation.count),
        _empirical_batch,
        workers=workers,
        max_in_flight=max(1, workers * 2),
        initializer=_initialize_generation_worker,
        initargs=(tokenizer, route.generation, global_seed, _empirical_payload(model)),
    ):
        yield from (record_from_json(record) for record in generated)


def ordered_parallel_batches(
    batches,
    worker,
    *,
    workers: int,
    max_in_flight: int,
    initializer=None,
    initargs=(),
):
    """Execute bounded process jobs and expose results in input ordinal order."""
    if workers <= 0 or max_in_flight <= 0:
        raise ValueError("generation workers and in-flight batch bound must be positive")
    if workers == 1:
        if initializer is not None:
            initializer(*initargs)
        for batch in batches:
            yield worker(batch)
        return
    iterator = enumerate(batches)
    pending = {}
    next_ordinal = 0
    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=initializer,
        initargs=initargs,
    ) as pool:
        for _ in range(max_in_flight):
            item = next(iterator, None)
            if item is None:
                break
            ordinal, batch = item
            pending[ordinal] = pool.submit(worker, batch)
        try:
            while pending:
                future = pending.pop(next_ordinal)
                yield future.result()
                next_ordinal += 1
                item = next(iterator, None)
                if item is not None:
                    ordinal, batch = item
                    pending[ordinal] = pool.submit(worker, batch)
        except BaseException:
            for future in pending.values():
                future.cancel()
            raise


def _initialize_generation_worker(tokenizer, generation, global_seed, context) -> None:
    global _WORKER_TOKENIZER, _WORKER_GENERATION, _WORKER_GLOBAL_SEED, _WORKER_CONTEXT
    _WORKER_TOKENIZER = tokenizer
    _WORKER_GENERATION = generation
    _WORKER_GLOBAL_SEED = global_seed
    _WORKER_CONTEXT = _restore_empirical_payload(context)


def _tokenizer_random_batch(ordinals):
    return tuple(
        record_to_json(record)
        for record in _generate_tokenizer_ordinals(
            _WORKER_GENERATION,
            _WORKER_TOKENIZER,
            ordinals,
            global_seed=_WORKER_GLOBAL_SEED,
        )
    )


def _text_token_batch(ordinals):
    path, token_count = _WORKER_CONTEXT
    config = _WORKER_GENERATION
    records = []
    with sqlite3.connect(path) as connection:
        session_config = getattr(config, "session", None)
        for unit_ordinal in ordinals:
            unit_turns = (
                1
                if session_config is None
                else _sample(
                    session_config.turns,
                    _rng(
                        _WORKER_GLOBAL_SEED,
                        "text-token-random",
                        unit_ordinal,
                        "session-turn-count",
                    ),
                )
            )
            for turn_ordinal in range(unit_turns):
                length = _sample(
                    config.input_tokens,
                    _rng(
                        _WORKER_GLOBAL_SEED,
                        "text-token-random",
                        unit_ordinal,
                        "input-token-count",
                        turn_ordinal,
                    ),
                )
                if length > token_count:
                    raise ValueError(
                        f"requested text-token window length {length} exceeds canonical "
                        f"text corpus {token_count}"
                    )
                stable_ordinal = (
                    unit_ordinal * 1_000_000 + turn_ordinal
                    if session_config is not None
                    else unit_ordinal
                )
                start = _rng(
                    _WORKER_GLOBAL_SEED,
                    "text-token-random",
                    unit_ordinal,
                    "window-start",
                    turn_ordinal,
                ).randrange(token_count - length + 1)
                token_ids = tuple(
                    row[0]
                    for row in connection.execute(
                        "SELECT token_id FROM tokens WHERE ordinal >= ? "
                        "ORDER BY ordinal LIMIT ?",
                        (start, length),
                    )
                )
                text = _WORKER_TOKENIZER.decode(token_ids)
                model_input = _model_input(config.input_kind, text)
                observed = len(
                    _WORKER_TOKENIZER.encode(
                        _input_text(model_input), add_special_tokens=False
                    )
                )
                if observed != length:
                    raise ValueError(
                        f"text-token window re-encoded to {observed} tokens, expected {length}"
                    )
                output_limit = (
                    None
                    if config.requested_output_tokens is None
                    else _sample(
                        config.requested_output_tokens,
                        _rng(
                            _WORKER_GLOBAL_SEED,
                            "text-token-random",
                            unit_ordinal,
                            "requested-output-token-count",
                            turn_ordinal,
                        ),
                    )
                )
                generated_session = session_config is not None
                sequence_id = f"generated-session-{unit_ordinal}"
                request_id = (
                    f"{sequence_id}:{turn_ordinal}"
                    if generated_session
                    else f"text-window-{unit_ordinal}"
                )
                records.append(
                    CanonicalWorkloadRecord(
                        source_request_id=request_id,
                        request_projection_id=None if generated_session else request_id,
                        model_input=model_input,
                        input_kind=config.input_kind,
                        source_order=stable_ordinal,
                        conversation_key=(
                            sequence_id if generated_session else None
                        ),
                        session_key=sequence_id if generated_session else None,
                        turn_ordinal=turn_ordinal if generated_session else None,
                        prepared_input_token_count=observed,
                        requested_output_limit=output_limit,
                        generated_session=generated_session,
                        metadata={
                            "generation_mode": "text-token-random",
                            "ordinal": unit_ordinal,
                        },
                    )
                )
    return tuple(record_to_json(record) for record in records)


def _empirical_batch(ordinals):
    return tuple(
        record_to_json(record)
        for record in _WORKER_CONTEXT.generate_ordinals(
            ordinals,
            global_seed=_WORKER_GLOBAL_SEED,
            tokenizer=_WORKER_TOKENIZER,
        )
    )


def _empirical_payload(model) -> dict[str, object]:
    return {
        "kind": "empirical-model",
        "version": model.version,
        "input_kind": model.input_kind.value,
        "unit_kind": model.unit_kind.value,
        "sample_limit": model.sample_limit,
        "archetypes": tuple(
            tuple(record_to_json(record) for record in archetype.records)
            for archetype in model.archetypes
        ),
        "structure_features": tuple(
            feature.as_mapping() for feature in model.structure_features
        ),
    }


def _restore_empirical_payload(context):
    if not isinstance(context, dict) or context.get("kind") != "empirical-model":
        return context
    from perf_benchmark.datasets.preparation.construction import WorkloadUnitKind
    from perf_benchmark.datasets.preparation.empirical import (
        EmpiricalArchetype,
        EmpiricalStructureFeatures,
        EmpiricalWorkloadModel,
    )

    return EmpiricalWorkloadModel(
        str(context["version"]),
        CanonicalInputKind(str(context["input_kind"])),
        WorkloadUnitKind(str(context["unit_kind"])),
        tuple(
            EmpiricalArchetype(tuple(record_from_json(record) for record in records))
            for records in context["archetypes"]
        ),
        int(context["sample_limit"]),
        tuple(
            EmpiricalStructureFeatures(
                tuple(tuple(role for role in roles) for roles in item.get("roles", ())),
                tuple(tuple(int(value) for value in lengths) for lengths in item.get("segment_lengths", ())),
                tuple(int(value) for value in item.get("current_token_counts", ())),
                tuple(int(value) for value in item.get("tool_counts", ())),
                int(item.get("turn_count", 0)),
                tuple(float(value) for value in item.get("inter_turn_gaps_seconds", ())),
            )
            for item in context.get("structure_features", ())
        ),
    )


def _spool_canonical_tokens(records, tokenizer) -> tuple[Path, int]:
    descriptor, name = tempfile.mkstemp(prefix="canonical-tokens-", suffix=".sqlite3")
    os.close(descriptor)
    path = Path(name)
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE tokens (ordinal INTEGER PRIMARY KEY, token_id INTEGER NOT NULL)")
    ordinal = 0
    try:
        for record in records:
            text = extract_canonical_text(record)
            if not text:
                continue
            token_ids = tokenizer.encode(text, add_special_tokens=False)
            connection.executemany(
                "INSERT INTO tokens VALUES (?, ?)",
                ((ordinal + index, token_id) for index, token_id in enumerate(token_ids)),
            )
            ordinal += len(token_ids)
        connection.commit()
    except BaseException:
        connection.close()
        path.unlink(missing_ok=True)
        raise
    connection.close()
    if ordinal == 0:
        path.unlink(missing_ok=True)
        raise ValueError("no usable canonical text tokens")
    return path, ordinal


def _ordinal_batches(count: int, batch_size: int = 32):
    for start in range(0, count, batch_size):
        yield tuple(range(start, min(count, start + batch_size)))


def _bounded_worker_count(route) -> int:
    cpu_bound = max(1, os.cpu_count() or 1)
    memory_bound = max(1, int(route.memory_budget_mb) // 128)
    return min(route.generation.count, cpu_bound, memory_bound)


def _model_input(kind: CanonicalInputKind, text: str):
    if kind is CanonicalInputKind.CHAT:
        return ChatInput((Message("user", text),))
    if kind is CanonicalInputKind.COMPLETION:
        return CompletionInput(text)
    if kind is CanonicalInputKind.EMBEDDING:
        return EmbeddingInput((text,))
    if kind is CanonicalInputKind.RERANK:
        return RerankInput(text, ("",))
    raise ValueError(f"unsupported tokenizer-random input kind: {kind.value}")


def _input_text(model_input) -> str:
    if isinstance(model_input, ChatInput):
        return " ".join(
            message.content
            for message in model_input.messages
            if isinstance(message.content, str)
        )
    if isinstance(model_input, CompletionInput):
        return model_input.prompt
    if isinstance(model_input, EmbeddingInput):
        return " ".join(model_input.texts)
    if isinstance(model_input, RerankInput):
        return " ".join((model_input.query, *model_input.documents))
    raise TypeError(f"unsupported generated input: {type(model_input)!r}")


def _token_text(tokenizer, count: int, rng: random.Random) -> str:
    special = set(getattr(tokenizer, "all_special_ids", ()))
    vocabulary = [value for value in range(2, int(tokenizer.vocab_size)) if value not in special]
    if not vocabulary:
        raise ValueError("tokenizer has no usable vocabulary tokens")
    return tokenizer.decode([rng.choice(vocabulary) for _ in range(count)])


def _sample(config, rng: random.Random) -> int:
    kind = config.kind
    if kind == "constant":
        return config.value
    if kind in {"uniform", "normal", "lognormal", "poisson", "zipf"}:
        low, high = config.minimum, config.maximum
        if kind == "uniform":
            return rng.randint(low, high)
        if kind == "normal":
            value = round(rng.gauss(config.mean, config.standard_deviation))
            return min(high, max(low, value))
        if kind == "lognormal":
            value = round(rng.lognormvariate(config.mean, config.sigma))
            return min(high, max(low, value))
        if kind == "poisson":
            value, product, limit = 0, 1.0, pow(2.718281828, -config.rate)
            while product > limit:
                value += 1
                product *= rng.random()
            return min(high, max(low, value))
        value = low + int((rng.random() ** config.alpha) * (high - low + 1))
        return min(high, max(low, value))
    if kind == "weighted":
        return rng.choices(
            [item.value for item in config.values],
            weights=[item.weight for item in config.values],
            k=1,
        )[0]
    if kind == "mixture":
        return rng.choices(
            [item.value for item in config.values],
            weights=[item.weight for item in config.values],
            k=1,
        )[0]
    raise ValueError(f"unsupported integer distribution kind: {kind!r}")


def _rng(global_seed: int, mode: str, unit_ordinal: int, domain: str, *labels: int):
    return random.Random(
        derive_generation_seed(global_seed, mode, unit_ordinal, domain, *labels)
    )


def derive_generation_seed(global_seed: int, *labels: str | int) -> int:
    material = "\0".join((str(global_seed), *(str(label) for label in labels)))
    digest = hashlib.blake2b(
        material.encode("ascii"), digest_size=16
    ).digest()
    return int.from_bytes(digest, "big")


__all__ = [
    "derive_generation_seed", "extract_canonical_text", "generate_empirical_records",
    "generate_text_token_records", "generate_tokenizer_random_records",
    "ordered_parallel_batches",
]
