from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass

from perf_benchmark.datasets.io.readers import DatasetReadError
from perf_benchmark.datasets.io.source_tokens import (
    iter_scalar_text_values,
    iter_source_records,
)


@dataclass(frozen=True, slots=True)
class EmpiricalTurn:
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class EmpiricalSession:
    turns: tuple[EmpiricalTurn, ...]


@dataclass(frozen=True, slots=True)
class EmpiricalProfile:
    sessions: tuple[EmpiricalSession, ...]
    source_sessions: int
    source_turns: int
    sample_limit: int
    max_turns: int

    def facts(self) -> dict[str, int]:
        return {
            "source_sessions": self.source_sessions,
            "source_turns": self.source_turns,
            "sampled_sessions": len(self.sessions),
            "sample_limit": self.sample_limit,
            "max_sampled_turns": max(map(lambda item: len(item.turns), self.sessions)),
        }


def learn_empirical_profile(
    source,
    tokenizer,
    prohibited,
    *,
    sample_limit: int,
    max_turns: int,
    seed: int,
) -> EmpiricalProfile:
    rng = random.Random(seed ^ 0x5EED5EED)
    prohibited = frozenset(prohibited)
    sampled: list[EmpiricalSession] = []
    source_sessions = source_turns = 0
    current_key: str | None = None
    current_turns: list[EmpiricalTurn] = []

    def retain() -> None:
        nonlocal source_sessions
        if not current_turns:
            return
        source_sessions += 1
        session = EmpiricalSession(tuple(current_turns))
        if len(sampled) < sample_limit:
            sampled.append(session)
            return
        index = rng.randrange(source_sessions)
        if index < sample_limit:
            sampled[index] = session

    for index, value in enumerate(iter_source_records(source)):
        turn = _turn(value, tokenizer, prohibited)
        if turn is None:
            continue
        source_turns += 1
        key = _session_key(value, index)
        if current_key is not None and key != current_key:
            retain()
            current_turns = []
        current_key = key
        if len(current_turns) < max_turns:
            current_turns.append(turn)
    retain()
    if not sampled:
        raise DatasetReadError("empirical source contains no usable text requests")
    return EmpiricalProfile(
        tuple(sampled), source_sessions, source_turns, sample_limit, max_turns
    )


def _turn(value, tokenizer, prohibited) -> EmpiricalTurn | None:
    if not isinstance(value, Mapping):
        input_tokens = _token_count(value, tokenizer, prohibited)
        return None if input_tokens == 0 else EmpiricalTurn(input_tokens, max(1, input_tokens // 4))
    usage = value.get("usage")
    usage = usage if isinstance(usage, Mapping) else {}
    messages = value.get("messages")
    input_tokens = _positive_int(usage.get("prompt_tokens")) or _token_count(
        messages if messages is not None else value, tokenizer, prohibited
    )
    output_tokens = _positive_int(usage.get("completion_tokens"))
    if output_tokens is None:
        answer = next(
            (value[key] for key in ("answer", "output", "response") if key in value),
            None,
        )
        output_tokens = _token_count(answer, tokenizer, prohibited)
    if input_tokens <= 0:
        return None
    return EmpiricalTurn(input_tokens, output_tokens or max(1, input_tokens // 4))


def _token_count(value, tokenizer, prohibited) -> int:
    return sum(
        1
        for text in iter_scalar_text_values(value)
        for token in tokenizer.encode(text, add_special_tokens=False)
        if token not in prohibited
    )


def _session_key(value, index: int) -> str:
    if isinstance(value, Mapping):
        key = value.get("conversation_id") or value.get("conversation_key")
        if isinstance(key, str) and key:
            return f"conversation:{key}"
    return f"record:{index}"


def _positive_int(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if value > 0 else None
