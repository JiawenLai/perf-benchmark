from __future__ import annotations

import hashlib
import random
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor

from perf_benchmark.core.models import ChatInput, CompletionInput, EmbeddingInput, Message, RerankInput, TextPart
from perf_benchmark.datasets.preparation import (
    CanonicalInputKind,
    CanonicalWorkloadRecord,
    HistoricalTokenUsage,
)


def generate_tokenizer_random_records(route, tokenizer) -> Iterator[CanonicalWorkloadRecord]:
    config = route.generation
    session_config = getattr(config, "session", None)
    turns = 1 if session_config is None else _sample(session_config.turns, random.Random(0))
    for unit_ordinal in range(config.count):
        rng = random.Random(_stable_seed(config.seed, unit_ordinal))
        unit_turns = turns if session_config is not None else 1
        for turn_ordinal in range(unit_turns):
            input_count = _sample(config.input_tokens, rng)
            model_input = _model_input(config.input_kind, _token_text(tokenizer, input_count, rng))
            observed = len(tokenizer.encode(_input_text(model_input), add_special_tokens=False))
            if observed != input_count:
                raise ValueError(
                    f"tokenizer generated {observed} input tokens for requested {input_count}"
                )
            output_limit = (
                None
                if config.requested_output_tokens is None
                else _sample(config.requested_output_tokens, rng)
            )
            generated_session = session_config is not None
            yield CanonicalWorkloadRecord(
                source_request_id=(
                    f"generated-session-{unit_ordinal}:{turn_ordinal}"
                    if generated_session
                    else f"generated-{unit_ordinal}"
                ),
                model_input=model_input,
                input_kind=config.input_kind,
                source_order=unit_ordinal * 1_000_000 + turn_ordinal,
                conversation_key=(
                    f"generated-session-{unit_ordinal}" if generated_session else None
                ),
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


def generate_text_token_records(route, records, tokenizer) -> Iterator[CanonicalWorkloadRecord]:
    corpus = []
    for record in records:
        text = extract_canonical_text(record)
        if text:
            corpus.extend(tokenizer.encode(text, add_special_tokens=False))
    if not corpus:
        raise ValueError("no usable canonical text tokens")
    config = route.generation
    for ordinal in range(config.count):
        length = _sample(config.input_tokens, random.Random(_stable_seed(config.seed, ordinal)))
        if length > len(corpus):
            raise ValueError(
                f"requested text-token window length {length} exceeds canonical text corpus {len(corpus)}"
            )
        start = ordinal % (len(corpus) - length + 1)
        text = tokenizer.decode(corpus[start : start + length])
        model_input = _model_input(config.input_kind, text)
        observed = len(tokenizer.encode(_input_text(model_input), add_special_tokens=False))
        if observed != length:
            raise ValueError(f"text-token window re-encoded to {observed} tokens, expected {length}")
        output_limit = (
            None
            if config.requested_output_tokens is None
            else _sample(config.requested_output_tokens, random.Random(_stable_seed(config.seed, ordinal)))
        )
        yield CanonicalWorkloadRecord(
            source_request_id=f"text-window-{ordinal}",
            model_input=model_input,
            input_kind=config.input_kind,
            source_order=ordinal,
            prepared_input_token_count=observed,
            requested_output_limit=output_limit,
            metadata={"generation_mode": "text-token-random", "ordinal": ordinal},
        )


def ordered_parallel_batches(batches, worker, *, workers: int, max_in_flight: int):
    """Execute bounded process jobs and expose results in input ordinal order."""
    if workers <= 0 or max_in_flight <= 0:
        raise ValueError("generation workers and in-flight batch bound must be positive")
    if workers == 1:
        for batch in batches:
            yield worker(batch)
        return
    iterator = enumerate(batches)
    pending = {}
    next_ordinal = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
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
            return round(rng.gauss(config.mean, config.standard_deviation))
        if kind == "lognormal":
            return round(rng.lognormvariate(config.mean, config.sigma))
        if kind == "poisson":
            value, product, limit = 0, 1.0, pow(2.718281828, -config.rate)
            while product > limit:
                value += 1
                product *= rng.random()
            return value
        return low + int((rng.random() ** config.alpha) * (high - low + 1))
    if kind == "weighted":
        return rng.choices(
            [item.value for item in config.values],
            weights=[item.weight for item in config.values],
            k=1,
        )[0]
    raise ValueError(f"unsupported integer distribution kind: {kind!r}")


def _stable_seed(global_seed: int, ordinal: int) -> int:
    digest = hashlib.blake2b(
        f"{global_seed}:{ordinal}".encode("ascii"), digest_size=16
    ).digest()
    return int.from_bytes(digest, "big")


__all__ = [
    "extract_canonical_text", "generate_text_token_records", "generate_tokenizer_random_records",
    "ordered_parallel_batches",
]
