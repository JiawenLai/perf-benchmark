from __future__ import annotations

import random
from dataclasses import dataclass

from perf_benchmark.randomness import keyed_rng


@dataclass(frozen=True, slots=True)
class SchedulingRandomness:
    """Derive isolated, repeatable scheduling draws from a run's global seed."""

    global_seed: int
    trial_identity: str

    def rng(self, domain: str, *ordinals: str | int) -> random.Random:
        return keyed_rng(
            self.global_seed, "scheduling", self.trial_identity, domain, *ordinals
        )

    def manifest(self) -> dict[str, object]:
        return {
            "derivation": "global-seed-v1",
            "global_seed": self.global_seed,
            "trial_identity": self.trial_identity,
        }
