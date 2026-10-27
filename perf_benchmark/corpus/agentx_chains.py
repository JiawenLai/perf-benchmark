# SPDX-FileCopyrightText: Copyright (c) 2025-2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Offline AgentX context-chain partitioning, adapted from agentx-harness.

The two-pass extension/seam rule follows ``weka_agent_chains.py`` at
0f885254c30522e58b601848ca70d5bed1662694. Only replay membership is retained;
auxiliary/worker-group labels and upstream request filters are not needed here.
"""

from dataclasses import dataclass, field
import heapq
import math

import numpy as np


def recorded_duration(request):
    value = request.get("api_time")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return value
    return None


def interval_end(request):
    """The upstream deterministic interval policy; not an observed end time."""
    return request["t"] + (recorded_duration(request) or 0)


def _lcp(left, right):
    length = min(len(left), len(right))
    if not length:
        return 0
    unequal = left[:length] != right[:length]
    first = int(unequal.argmax())
    return first if unequal[first] else length


@dataclass(slots=True)
class _Chain:
    requests: list = field(default_factory=list)
    fork_outer: int | None = None
    fork_depth: int = 0
    fork_time: float = 0
    spliced_into: int | None = None
    tail_outer: int = -1
    tail_hash: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.int64))
    tail_end: float = 0
    tail_model: str | None = None

    def append(self, index, request):
        self.requests.append((index, request))
        if request["hash_ids"]:
            self.tail_outer = index
            self.tail_hash = np.asarray(request["hash_ids"], dtype=np.int64)
            self.tail_end = interval_end(request)
            self.tail_model = request["model"]

    def last_hash_index(self):
        return next((index for index, request in reversed(self.requests) if request["hash_ids"]), None)


def _extension(chains, hashes, request):
    best, depth = None, -1
    for index, chain in enumerate(chains):
        length = len(chain.tail_hash)
        if not length or length > len(hashes) or length <= depth:
            continue
        if chain.tail_model != request["model"] or chain.tail_end > request["t"] + 1e-6:
            continue
        if np.array_equal(chain.tail_hash, hashes[:length]):
            best, depth = index, length
    return best


def _fork_tail(chains, hashes):
    best, key = None, (0, 0)
    for index, chain in enumerate(chains):
        depth = _lcp(chain.tail_hash, hashes)
        candidate = depth, len(chain.tail_hash)
        if depth and candidate > key:
            best, key = index, candidate
    return best, key[0]


def _elect(chains, registered, tail):
    end, blocks = interval_end(tail), len(tail["hash_ids"])
    candidates = []
    for index in registered:
        chain = chains[index]
        first = chain.requests[0][1]
        if not chain.fork_depth or first["model"] != tail["model"] or end > first["t"] + 1e-6:
            continue
        # Both conditions are required: neither long gaps nor context edits
        # alone turn an otherwise valid continuation into a separate agent.
        if blocks and first["t"] - end > 3600 and chain.fork_depth / blocks < 0.5:
            continue
        candidates.append(index)
    return max(candidates, key=lambda index: (chains[index].fork_depth,
               -chains[index].fork_time, -index), default=None)


def _resolve_seams(chains, forks, owners, requests):
    keys = list(forks)
    heapq.heapify(keys)
    processed = set()
    while keys:
        source = heapq.heappop(keys)
        if source in processed:
            continue
        processed.add(source)
        owner = owners[source]
        chain = chains[owner]
        if chain.last_hash_index() != source:
            continue
        registered = [index for index in forks[source] if chains[index].spliced_into is None]
        elected = _elect(chains, registered, requests[source])
        if elected is None:
            continue
        target = chains[elected]
        chain.requests.extend(target.requests)
        for index, _ in target.requests:
            owners[index] = owner
        target.spliced_into = owner
        new_tail = chain.last_hash_index()
        if new_tail is None:
            continue
        hashes = np.asarray(requests[new_tail]["hash_ids"], dtype=np.int64)
        rekeyed = False
        for index in registered:
            candidate = chains[index]
            if index == elected or candidate.spliced_into is not None:
                continue
            depth = _lcp(hashes, np.asarray(candidate.requests[0][1]["hash_ids"], dtype=np.int64))
            if depth:
                candidate.fork_outer, candidate.fork_depth = new_tail, depth
                forks.setdefault(new_tail, []).append(index)
                rekeyed = True
        if rekeyed:
            processed.discard(new_tail)
            heapq.heappush(keys, new_tail)


def _preamble(normals):
    """Keep the one prefix-disjoint setup call, without making it the root."""
    if len(normals) < 2 or not normals[0][1]["hash_ids"]:
        return [], normals
    first, rest = normals[0], normals[1:]
    hashes = np.asarray(first[1]["hash_ids"], dtype=np.int64)
    if any(_lcp(hashes, np.asarray(request["hash_ids"], dtype=np.int64)) for _, request in rest):
        return [], normals
    if first[1]["out"] > 64:
        other_blocks = {value for _, request in rest for value in request["hash_ids"]}
        if not other_blocks.isdisjoint(first[1]["hash_ids"]):
            return [], normals
    return [first], rest


def context_chains(normals):
    """Return live main/worker chain details, retaining requests and fork facts."""
    ordered = sorted(normals, key=lambda item: (item[1]["t"], item[0]))
    preamble, ordered = _preamble(ordered)
    if not ordered:
        return [_Chain(requests=preamble)] if preamble else []
    chains, owners, forks, requests = [], {}, {}, dict(ordered)
    for index, request in ordered:
        if not request["hash_ids"]:
            if not chains:
                chains.append(_Chain())
            chains[0].requests.append((index, request))
            owners[index] = 0
            continue
        hashes = np.asarray(request["hash_ids"], dtype=np.int64)
        target = _extension(chains, hashes, request)
        if not chains:
            chains.append(_Chain())
            target = 0
        if target is None:
            parent, depth = _fork_tail(chains, hashes)
            if parent is None and all(not len(chain.tail_hash) for chain in chains):
                target = 0
            else:
                target = len(chains)
                source = chains[parent].tail_outer if parent is not None else None
                chains.append(_Chain(fork_outer=source, fork_depth=depth, fork_time=request["t"]))
                if source is not None and depth:
                    forks.setdefault(source, []).append(target)
        chains[target].append(index, request)
        owners[index] = target
    _resolve_seams(chains, forks, owners, requests)
    main = owners[ordered[0][0]]
    workers = [index for index, chain in enumerate(chains)
               if chain.spliced_into is None and index != main]
    workers.sort(key=lambda index: (chains[index].requests[0][1]["t"], chains[index].requests[0][0]))
    chains[main].requests = sorted(preamble + chains[main].requests, key=lambda item: (item[1]["t"], item[0]))
    return [chains[main], *(chains[index] for index in workers)]


def completion_frontiers(chains):
    """Cross-stream interval frontiers in one captured agent's scope.

    Same-start requests are unordered. Touching intervals are ordered. The
    per-chain predecessor is represented separately by the caller.
    """
    intervals = [[(index, request["t"], interval_end(request)) for index, request in chain]
                 for chain in chains]
    output = {}
    for stream, targets in enumerate(intervals):
        for index, start, _ in targets:
            frontier = []
            for other, candidates in enumerate(intervals):
                if other == stream:
                    continue
                completed = [item for item in candidates if item[1] < start and item[2] <= start]
                if completed:
                    frontier.append(max(completed, key=lambda item: (item[2], item[1], item[0])))
            output[index] = [item[0] for item in frontier
                             if not any(item[1] < later[1] and item[2] <= later[1]
                                        for later in frontier if later is not item)]
    return output
