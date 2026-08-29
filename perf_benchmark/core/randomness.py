"""Deterministic keyed random streams and scheduling draws."""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass


def keyed_seed(global_seed: int, *keys: str | int) -> int:
    material = "\0".join((str(global_seed), *(str(key) for key in keys)))
    digest = hashlib.blake2b(material.encode("utf-8"), digest_size=16).digest()
    return int.from_bytes(digest, "big")


def keyed_rng(global_seed: int, *keys: str | int) -> random.Random:
    return random.Random(keyed_seed(global_seed, *keys))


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


__all__ = ["SchedulingRandomness", "keyed_rng", "keyed_seed"]
