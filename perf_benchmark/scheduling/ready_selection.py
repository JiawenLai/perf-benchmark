from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from perf_benchmark.core.models import ReadyDispatch
from perf_benchmark.scheduling.randomness import SchedulingRandomness


class ReadyCandidate(Protocol):
    candidate_id: str
    session_id: str | None
    session_order: int | None


@dataclass(slots=True)
class ReadySelectionPolicy:
    mode: ReadyDispatch
    session_reselection_probability: float = 0.0
    randomness: SchedulingRandomness | None = None
    _event_ordinal: int = field(default=0, init=False, repr=False)
    _reselection_ordinal: int = field(default=0, init=False, repr=False)
    _round_robin_after: int | None = field(default=None, init=False, repr=False)
    _preferred_candidate_ids: set[str] = field(default_factory=set, init=False, repr=False)

    def __post_init__(self) -> None:
        self.mode = ReadyDispatch(self.mode)
        if self.mode not in {ReadyDispatch.ROUND_ROBIN, ReadyDispatch.RANDOM}:
            raise ValueError("ready selection supports only round-robin and random")
        if not 0 <= self.session_reselection_probability <= 1:
            raise ValueError("session_reselection_probability must be between 0 and 1")

    def bind_randomness(self, randomness: SchedulingRandomness) -> None:
        self.randomness = randomness

    def choose(self, ready: tuple[ReadyCandidate, ...]) -> ReadyCandidate:
        if not ready:
            raise ValueError("ready selection requires candidates")
        candidates = (
            tuple(
                candidate
                for candidate in ready
                if candidate.candidate_id in self._preferred_candidate_ids
            )
            or ready
        )
        if self.mode is ReadyDispatch.RANDOM:
            if self.randomness is None:
                raise RuntimeError("random ready selection requires scheduling randomness")
            ordered = tuple(sorted(candidates, key=lambda candidate: candidate.candidate_id))
            event_ordinal = self._event_ordinal
            self._event_ordinal += 1
            return self.randomness.rng(
                "ready-selection", event_ordinal, *(candidate.candidate_id for candidate in ordered)
            ).choice(ordered)
        if any(candidate.session_order is None for candidate in candidates):
            raise ValueError("round-robin selection requires stable Session order")
        ordered = sorted(candidates, key=lambda candidate: candidate.session_order)
        return next(
            (
                candidate
                for candidate in ordered
                if self._round_robin_after is None
                or candidate.session_order > self._round_robin_after
            ),
            ordered[0],
        )

    def offer_continuity(self, candidate: ReadyCandidate) -> None:
        probability = self.session_reselection_probability
        if probability == 1:
            return
        if probability == 0:
            self._preferred_candidate_ids.add(candidate.candidate_id)
            return
        if self.randomness is None:
            raise RuntimeError("session reselection requires scheduling randomness")
        ordinal = self._reselection_ordinal
        self._reselection_ordinal += 1
        draw = self.randomness.rng(
            "session-reselection", ordinal, candidate.session_id or candidate.candidate_id
        ).random()
        if draw >= probability:
            self._preferred_candidate_ids.add(candidate.candidate_id)

    def offer_preference(self, candidate: ReadyCandidate) -> None:
        self._preferred_candidate_ids.add(candidate.candidate_id)

    def commit(self, candidate: ReadyCandidate) -> None:
        self._preferred_candidate_ids.discard(candidate.candidate_id)
        if self.mode is ReadyDispatch.ROUND_ROBIN:
            if candidate.session_order is None:
                raise ValueError("round-robin selection requires stable Session order")
            self._round_robin_after = candidate.session_order
