from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SchedulingRandomness:
    """Derive isolated, repeatable scheduling draws from a run's global seed."""

    global_seed: int
    trial_identity: str

    def rng(self, domain: str, *ordinals: str | int) -> random.Random:
        material = json.dumps(
            [self.global_seed, "scheduling", self.trial_identity, domain, *ordinals],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        digest = hashlib.blake2b(material.encode(), digest_size=16).digest()
        return random.Random(int.from_bytes(digest, "big"))

    def manifest(self) -> dict[str, object]:
        return {
            "derivation": "global-seed-v1",
            "global_seed": self.global_seed,
            "trial_identity": self.trial_identity,
        }
