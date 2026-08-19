"""Deterministic keyed random streams shared by all stochastic policies."""

from __future__ import annotations

import hashlib
import random


def keyed_seed(global_seed: int, *keys: str | int) -> int:
    material = "\0".join((str(global_seed), *(str(key) for key in keys)))
    digest = hashlib.blake2b(material.encode("utf-8"), digest_size=16).digest()
    return int.from_bytes(digest, "big")


def keyed_rng(global_seed: int, *keys: str | int) -> random.Random:
    return random.Random(keyed_seed(global_seed, *keys))


__all__ = ["keyed_rng", "keyed_seed"]
