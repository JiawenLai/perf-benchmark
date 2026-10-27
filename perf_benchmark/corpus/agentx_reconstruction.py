# SPDX-FileCopyrightText: Copyright (c) 2025-2026 NVIDIA CORPORATION & AFFILIATES.
# SPDX-License-Identifier: Apache-2.0
"""Offline AgentX 1.0.7 recorded-context reconstruction.

The token geometry is adapted from SemiAnalysisAI/agentx-harness, commit
0f885254c30522e58b601848ca70d5bed1662694 (Apache-2.0): weka_synth_buf.py,
weka_trace.py, hash_ids_synthesis.py and generator/prompt.py. See the third-party
notice. Complete snapshots contain recorded synthetic history, never live output.
"""

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import random

from .trace_sources import _agentx, raw_rows
from .agentx_chains import _preamble, context_chains, interval_end


REVISION = "0f885254c30522e58b601848ca70d5bed1662694"
_BLOCK = 64
_CACHE_ENTRIES = 8192


def _seed(value):
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


def _corpus_tokens(path, tokenizer):
    tokens, lines, size = [], [], 0
    with Path(path).open(encoding="utf-8") as stream:
        for raw in stream:
            line = raw.strip()
            if not line:
                continue
            lines.append(line)
            size += len(line)
            if size >= 10_000:
                tokens.extend(tokenizer.encode(" ".join(lines)))
                lines, size = [], 0
    if lines:
        tokens.extend(tokenizer.encode(" ".join(lines)))
    if len(tokens) < _BLOCK:
        raise ValueError("AgentX text_corpus must encode to at least 64 tokens")
    return tokens


class _Text:
    """One shared corpus and a root-local bounded cache of hash offsets only."""

    def __init__(self, corpus, seed, root):
        self.corpus = corpus
        self.seed = _seed(f"{seed}:dataset.prompt.corpus")
        self.root = root
        self.offsets = OrderedDict()

    def blocks(self, hashes):
        result = []
        for value in hashes:
            if value in self.offsets:
                start = self.offsets.pop(value)
            else:
                seed = _seed(f"{self.seed}:{self.root}:{value}")
                start = random.Random(seed).randrange(len(self.corpus))
            self.offsets[value] = start
            if len(self.offsets) > _CACHE_ENTRIES:
                self.offsets.popitem(last=False)
            end = start + _BLOCK
            result.extend(self.corpus[start:end])
            if end > len(self.corpus):
                result.extend(self.corpus[:end - len(self.corpus)])
        return result

    def partial(self, length, seed):
        if length <= 0:
            return []
        if length > len(self.corpus):
            raise ValueError("AgentX text_corpus is shorter than the required synthetic tail")
        offset = _seed(seed) % max(len(self.corpus) - length, 1)
        return self.corpus[offset:offset + length]


def _geometry(previous, current, length):
    lcp = 0
    for left, right in zip(previous, current):
        if left != right:
            break
        lcp += 1
    covered = min(len(current), length // _BLOCK)
    tail = length % _BLOCK + max(0, length // _BLOCK - len(current)) * _BLOCK
    return lcp, covered, max(0, covered - lcp), tail


def _assistant_caps(requests):
    """Reserve a user block before a later block-aligned context pullback."""
    caps, owners, starts = [None] * len(requests), [], [0] * len(requests)
    for index, request in enumerate(requests):
        previous = requests[index - 1]["hash_ids"] if index else []
        lcp, covered, _, tail = _geometry(previous, request["hash_ids"], request["in"])
        if not index:
            owners = [0] * covered
            continue
        effective = min(lcp, len(owners))
        starts[index] = effective
        added = max(0, covered - effective)
        if not added and not tail and effective:
            owner = owners[effective - 1]
            bound = effective - 1 - starts[owner]
            if owner and bound >= 0:
                caps[owner] = bound if caps[owner] is None else min(caps[owner], bound)
        del owners[effective:]
        owners.extend([index] * added)
    return caps


@dataclass
class _Segment:
    role: str
    blocks: int
    tokens: list[int]
    content: str


class _Chat:
    """Per-chain mutable token segments; each return value is a fresh snapshot."""

    def __init__(self, tokenizer, text):
        self.tokenizer, self.text = tokenizer, text
        self.segments = []
        self.emitted = 0

    def _append(self, role, blocks, tokens):
        self.segments.append(_Segment(role, blocks, tokens, self.tokenizer.decode(tokens)))

    def _truncate(self, target):
        if target <= 0:
            disturbed = 0 if self.segments else None
            self.segments.clear()
            return disturbed
        cursor = 0
        for index, segment in enumerate(self.segments):
            end = cursor + segment.blocks
            if end < target:
                cursor = end
                continue
            if end == target:
                disturbed = None
                overhang = len(segment.tokens) - segment.blocks * _BLOCK
                if overhang > 0:
                    segment.tokens = segment.tokens[:-overhang]
                    segment.content = self.tokenizer.decode(segment.tokens)
                    disturbed = index
                if disturbed is None and index + 1 < len(self.segments):
                    disturbed = index + 1
                del self.segments[index + 1:]
                return disturbed
            if cursor == target:
                del self.segments[index:]
                return index
            segment.blocks = target - cursor
            segment.tokens = segment.tokens[:segment.blocks * _BLOCK]
            segment.content = self.tokenizer.decode(segment.tokens)
            del self.segments[index + 1:]
            return index
        return None

    def build(self, request, previous, *, seed, tool_tokens=0, system_tokens=0, cap=None):
        hashes, length = request["hash_ids"], request["in"]
        disturbed = None
        if previous is None:
            covered = min(length // _BLOCK, len(hashes))
            prefix = math.ceil((tool_tokens + system_tokens) / _BLOCK)
            if prefix > len(hashes):
                raise ValueError("AgentX declared system prefix exceeds recorded hash blocks")
            prefix = min(prefix, covered)
            if prefix:
                self._append("system", prefix, self.text.blocks(hashes[:prefix]))
            user = self.text.blocks(hashes[prefix:covered])
            user.extend(self.text.partial(length - covered * _BLOCK, seed))
            if user or not self.segments:
                self._append("user", covered - prefix, user)
        else:
            lcp, covered, added, tail = _geometry(previous["hash_ids"], hashes, length)
            disturbed = self._truncate(lcp)
            region = self.text.blocks(hashes[lcp:covered]) + self.text.partial(tail, seed)
            assistant = math.ceil(previous["out"] / _BLOCK) if previous["out"] > 0 else 0
            if not any(segment.role == "user" for segment in self.segments):
                assistant = 0
            assistant = min(assistant, added)
            if cap is not None:
                assistant = min(assistant, cap)
            if not tail and assistant == added and assistant > 0:
                assistant -= 1
            if assistant:
                self._append("assistant", assistant, region[:assistant * _BLOCK])
            user = region[assistant * _BLOCK:]
            if user:
                self._append("user", added - assistant, user)
        changed = disturbed is not None and disturbed < self.emitted
        retry = self.emitted > 0 and self.emitted == len(self.segments) and not changed
        reset = self.emitted > 0 and (changed or retry)
        self.emitted = len(self.segments)
        return [{"role": segment.role, "content": segment.content} for segment in self.segments], reset


def _scope(row, path):
    scope = row
    for index in path:
        scope = scope["requests"][index]
    return scope


def _worker_groups(chains):
    """Official shared-fork, strictly overlapping groups of at least 3 workers."""
    owners = {index: owner for owner, chain in enumerate(chains)
              for index, _ in chain.requests}
    buckets = defaultdict(list)
    for index, chain in enumerate(chains[1:], 1):
        if chain.fork_depth > 0 and chain.fork_outer in owners:
            buckets[owners[chain.fork_outer], chain.fork_outer].append(index)
    groups = []
    def key(index):
        return chains[index].requests[0][1]["t"], chains[index].requests[0][0]
    for members in buckets.values():
        component, end = [], -math.inf
        for index in sorted(members, key=key):
            start = key(index)[0]
            if start >= end and component:
                if len(component) >= 3:
                    groups.append(component)
                component = []
            component.append(index)
            end = max(end if len(component) > 1 else -math.inf,
                      max(interval_end(request) for _, request in chains[index].requests))
        if len(component) >= 3:
            groups.append(component)
    groups.sort(key=lambda group: key(group[0]))
    return {index: (group_index, member) for group_index, group in enumerate(groups)
            for member, index in enumerate(group)}


def _chain_specs(container, root):
    normals = [(index, {**request, "hash_ids": request.get("hash_ids") or []})
               for index, request in enumerate(container["requests"])
               if request["type"] != "subagent"]
    details = context_chains(normals)
    if not details:
        return {}
    preamble, _ = _preamble(sorted(normals, key=lambda item: (item[1]["t"], item[0])))
    preamble_indices = {index for index, _ in preamble}
    main = [request for index, request in details[0].requests if index not in preamble_indices]
    first_hash = next((request["hash_ids"] for request in main if request["hash_ids"]), [])
    peak = max((request["in"] for request in main), default=0)
    main_model = main[0]["model"] if main else None
    worker_groups = _worker_groups(details)
    child = "agent_id" in container
    primary = f"{root}::sa:{container['agent_id']}" if child else root
    tool, system = container.get("tool_tokens") or 0, container.get("system_tokens") or 0
    if any(type(value) is not int or value < 0 for value in (tool, system)):
        raise ValueError("AgentX declared tool/system token counts must be non-negative integers")
    specs = {}
    for index, chain in enumerate(details):
        requests = [request for _, request in chain.requests]
        init_tool, init_system, session = tool, system, primary
        if index:
            first = requests[0]
            auxiliary = len(requests) == 1 and (
                first["model"] != main_model or first["in"] < max(16384, int(.1 * peak)))
            reduction = len(requests) == 1 and 0 < first["out"] < 4000 and first["in"] >= 16384 and first["in"] > 20 * first["out"]
            if auxiliary or reduction:
                suffix = f"aux:{index - 1:03d}"
            elif index in worker_groups:
                group, member = worker_groups[index]
                suffix = f"wg:{group:03d}_{member:03d}"
            else:
                suffix = f"fa:{index - 1:03d}"
            session = f"{primary}{':' if child else '::'}{suffix}"
            declared = math.ceil((tool + system) / _BLOCK)
            candidate = (next((request["hash_ids"] for request in requests if request["hash_ids"]), [])
                         if child else first["hash_ids"])
            if not (declared and len(candidate) >= declared and len(first_hash) >= declared
                    and candidate[:declared] == first_hash[:declared]):
                init_tool, init_system = 0, 0
        specs[tuple(index for index, _ in chain.requests)] = session, init_tool, init_system
    return specs


def agentx_requests(path, *, root_interval_s, mode, tokenizer, text_corpus, seed):
    """Yield existing trace identities with complete official Chat snapshots."""
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("seed must be an integer in [0, 2**64)")
    if mode not in {"timeline", "causal"}:
        raise ValueError("AgentX mode must be timeline or causal")
    if not isinstance(root_interval_s, (int, float)) or isinstance(root_interval_s, bool) or not math.isfinite(root_interval_s) or root_interval_s <= 0:
        raise ValueError("AgentX root_interval_s must be positive and finite")
    corpus = _corpus_tokens(text_corpus, tokenizer)
    seen = set()
    for root_index, row in enumerate(raw_rows(path)):
        root = str(row["id"])
        if root in seen:
            raise ValueError("duplicate AgentX root identity")
        seen.add(root)
        entries = list(_agentx(row, root_index, root_interval_s, mode))
        chains = defaultdict(list)
        for entry in entries:
            chains[entry["metadata"]["source_chain_id"]].append(entry)
        text = _Text(corpus, seed, str(row["id"]))
        scope_specs = {}
        for chain_entries in chains.values():
            chain_entries.sort(key=lambda entry: entry["turn_order_key"])
            chain = [_scope(row, entry["metadata"]["source_request_path"]) for entry in chain_entries]
            requests = [{**request, "hash_ids": request.get("hash_ids") or []} for request in chain]
            if any(type(request["in"]) is not int or request["in"] <= 0
                   or type(request["out"]) is not int or request["out"] < 0 for request in requests):
                raise ValueError("AgentX source input must be positive and output non-negative integers")
            first = chain_entries[0]["metadata"]
            scope_path = tuple(first["source_request_path"][:-1])
            if scope_path not in scope_specs:
                scope_specs[scope_path] = _chain_specs(_scope(row, scope_path), str(row["id"]))
            indices = tuple(entry["metadata"]["source_request_path"][-1] for entry in chain_entries)
            session, tool, system = scope_specs[scope_path][indices]
            caps, chat = _assistant_caps(requests), _Chat(tokenizer, text)
            previous = None
            for index, (entry, request) in enumerate(zip(chain_entries, requests, strict=True)):
                messages, reset = chat.build(request, previous,
                    seed=f"{session}:turn_{index}:partial_tail", tool_tokens=tool,
                    system_tokens=system, cap=caps[index])
                yield {**entry, "request": {"messages": messages}, "kind": "chat",
                       "metadata": {**entry["metadata"], "reconstruction_revision": REVISION,
                                    "context_reset": reset, "reconstruction_source": "official_synthetic_corpus",
                                    "reconstruction_session_id": session}}
                previous = request
