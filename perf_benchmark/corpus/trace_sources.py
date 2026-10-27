"""Read the published source schemas; no request synthesis occurs here."""

import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from urllib.parse import quote

import pyarrow.parquet as pq

from .agentx_chains import completion_frontiers, context_chains, interval_end, recorded_duration


_AGENTX_NORMAL_FIELDS = {"t", "type", "model", "in", "out", "hash_ids", "input_types",
                         "output_types", "stop", "api_time", "think_time", "ttft"}
_AGENTX_SUBAGENT_FIELDS = {"t", "type", "agent_id", "subagent_type", "duration_ms", "total_tokens",
                           "tool_use_count", "status", "requests", "models", "tool_tokens", "system_tokens"}


def _number(value, name, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < (1 if positive else 0):
        raise ValueError(f"{name} must be finite and {'positive' if positive else 'nonnegative'}")
    return value


def _time(value, scale=1, utc=False):
    if utc:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    return datetime.fromtimestamp(_number(value, "timestamp") / scale, timezone.utc).isoformat()


def raw_rows(path):
    path = Path(path)
    if path.suffix == ".parquet":
        for batch in pq.ParquetFile(path).iter_batches(batch_size=64):
            yield from batch.to_pylist()
    elif path.suffix in {".jsonl", ".json"}:
        with path.open() as stream:
            if path.suffix == ".json":
                value = json.load(stream)
                if isinstance(value, dict) and "rows" in value:  # official HF viewer download
                    yield from (entry["row"] for entry in value["rows"])
                elif isinstance(value, list):
                    yield from value
                else:
                    yield value
            else:
                for line in stream:
                    if line.strip():
                        yield json.loads(line)
    elif path.suffix == ".csv":
        with path.open(newline="") as stream:
            yield from csv.DictReader(stream)
    else:
        raise ValueError("trace input must be official JSONL, JSON, CSV, or Parquet")


def source_requests(source, path, *, root_interval_s=None, mode="timeline"):
    if source == "servegen":
        raise ValueError("ServeGen chunk-*-trace.csv contains generation parameters, not requests")
    if source == "agentx":
        if root_interval_s is None or root_interval_s <= 0:
            raise ValueError("AgentX requires positive synthetic root_interval_s")
        identities = set()
        for root_index, row in enumerate(raw_rows(path)):
            if row.get("id") in identities:
                raise ValueError("duplicate AgentX root identity")
            identities.add(row.get("id"))
            yield from _agentx(row, root_index, root_interval_s, mode)
        return
    for index, row in enumerate(raw_rows(path)):
        identity = f"{source}:{index}"
        if source == "qwen-bailian":
            required = {"chat_id", "parent_chat_id", "timestamp", "input_length", "output_length", "type", "turn", "hash_ids"}
            if set(row) != required:
                raise ValueError("Bailian source fields do not match the official schema")
            meta = {"source_block_size": 16, "source_time_basis": "trace_relative", "source_type": row["type"],
                    "source_turn": row["turn"], "source_parent_id": str(row["parent_chat_id"])}
            yield dict(id=identity, session=identity, source_session=str(row["chat_id"]),
                       created=_time(row["timestamp"]), input=row["input_length"], output=row["output_length"],
                       hashes=row["hash_ids"], metadata=meta)
        elif source == "mooncake":
            if set(row) != {"timestamp", "input_length", "output_length", "hash_ids"}:
                raise ValueError("Mooncake source fields do not match the official schema")
            yield dict(id=identity, session=identity, source_session=None,
                       created=_time(row["timestamp"], 1000), input=row["input_length"],
                       output=row["output_length"], hashes=row["hash_ids"],
                       metadata={"source_block_size": 512, "source_time_basis": "trace_relative"})
        elif source == "burstgpt":
            old = {"Timestamp", "Model", "Request tokens", "Response tokens", "Total tokens", "Log Type"}
            new = old | {"Session ID", "Elapsed time"}
            schema = "v2" if set(row) == new else "legacy" if set(row) == old else None
            if schema is None:
                raise ValueError("BurstGPT CSV columns do not match legacy or v2 release")
            session = row.get("Session ID") if schema == "v2" and "conversation" in row["Log Type"].lower() else None
            yield dict(id=identity, session=identity, source_session=session,
                       created=_time(float(row["Timestamp"])), input=int(row["Request tokens"]),
                       output=int(row["Response tokens"]), hashes=None,
                       metadata={"source_schema": schema, "source_model": row["Model"], "source_log_type": row["Log Type"],
                                 "source_time_basis": "trace_relative", "source_elapsed_s": row.get("Elapsed time")})
        elif source == "azure-2024":
            if set(row) != {"TIMESTAMP", "ContextTokens", "GeneratedTokens"}:
                raise ValueError("Azure 2024 CSV columns do not match the one-week release")
            yield dict(id=identity, session=identity, source_session=None,
                       created=_time(row["TIMESTAMP"], utc=True), input=int(row["ContextTokens"]),
                       output=int(row["GeneratedTokens"]), hashes=None,
                       metadata={"source_time_basis": "utc"})
        else:
            raise ValueError(f"unknown production trace source: {source}")


def _agentx(row, root_index, interval, mode):
    required = {"id", "models", "block_size", "hash_id_scope", "requests"}
    if not required <= row.keys() or set(row) - required - {"tool_tokens", "system_tokens", "totals"}:
        raise ValueError("AgentX row does not match WEKA schema")
    if row["block_size"] != 64 or row["hash_id_scope"] != "local":
        raise ValueError("AgentX requires local 64-token hashes")
    root = str(row["id"])
    origin = root_index * interval
    root_ns = round(origin * 1e9)
    anchored = set()

    def edge(target, predecessor, event, delay):
        if mode != "causal":
            return
        dependencies = target["causal"]["dependencies"]
        value = {"node_id": predecessor["id"], "event": event, "delay_ns": round(max(0, delay) * 1e9)}
        for existing in dependencies:
            if (existing["node_id"], existing["event"]) == (value["node_id"], event):
                existing["delay_ns"] = max(existing["delay_ns"], value["delay_ns"])
                return
        dependencies.append(value)

    def launch(first, predecessor, source, spawn_at):
        duration = recorded_duration(source)
        overlap = duration is not None and duration > 0 and spawn_at < source["t"] + duration
        # AgentX 1.0.7 dispatches overlapping SPAWN at parent issue; otherwise
        # it waits for completion and replays only the child's in-branch offset.
        event = "started" if overlap else "completed"
        anchor = source["t"] if overlap else spawn_at
        edge(first, predecessor, event, first["metadata"]["source_relative_s"] - anchor)
        first["metadata"]["source_spawn_node_id"] = predecessor["id"]
        anchored.add(first["id"])

    def walk(requests, branch, parent_session=None, spawn_at=None, path=()):
        normals, subagents = [], []
        for index, request in enumerate(requests):
            at = _number(request["t"], "AgentX request t")
            if spawn_at is not None and at + 1e-6 < spawn_at:
                raise ValueError("AgentX child timestamp precedes its spawn; root-relative timestamps are required")
            kind = request["type"]
            allowed = (_AGENTX_SUBAGENT_FIELDS if kind == "subagent" else _AGENTX_NORMAL_FIELDS
                       if kind == "s" else _AGENTX_NORMAL_FIELDS - {"ttft"})
            extra = set(request) - allowed
            # Arrow struct unions represent other variants' known fields as
            # null. This is a container encoding, not another source schema.
            if any(name not in _AGENTX_NORMAL_FIELDS | _AGENTX_SUBAGENT_FIELDS or request[name] is not None
                   for name in extra):
                raise ValueError("unsupported AgentX request schema")
            request = {name: value for name, value in request.items() if name in allowed}
            if kind == "subagent":
                if not isinstance(request.get("agent_id"), str) or not request["agent_id"]:
                    raise ValueError("AgentX agent_id must be non-empty text")
                subagents.append((index, request))
                continue
            if kind not in {"n", "s"}:
                raise ValueError("unsupported AgentX request schema")
            if not isinstance(request.get("model"), str) or not request["model"]:
                raise ValueError("AgentX request model must be non-empty text")
            hashes = request.get("hash_ids")
            if hashes is None:
                hashes = []
            if not isinstance(hashes, list) or any(type(value) is not int for value in hashes):
                raise ValueError("AgentX hash_ids must be a list")
            request = {**request, "hash_ids": hashes}
            normals.append((index, request))
        chains = [chain.requests for chain in context_chains(normals)]
        main = chains[0] if chains else []
        own_session = f"agentx:{root}:{branch}"
        rows, by_index, streams = [], {}, []
        for chain_index, chain in enumerate(chains):
            chain_id = branch if chain_index == 0 else f"{branch}#chain-{chain_index}"
            session = f"agentx:{root}:{chain_id}"
            stream = []
            for ordinal, (index, request) in enumerate(chain):
                at, identity = request["t"], f"agentx:{root}:{branch}:{index}"
                duration = recorded_duration(request)
                think = request.get("think_time")
                valid_think = (isinstance(think, (int, float)) and not isinstance(think, bool)
                               and math.isfinite(think) and think >= 0)
                metadata = {"source_block_size": 64, "hash_id_scope": "local",
                            "source_time_basis": "synthetic_root_arrivals", "source_relative_s": at,
                            "source_api_time_s": duration,
                            "source_request_end_s": at + duration if duration is not None else None,
                            "source_api_time_availability": "recorded" if duration is not None else
                                "missing" if request.get("api_time") is None else "invalid",
                            "source_think_time_s": think if valid_think else None,
                            "source_think_time_availability": "recorded" if valid_think else
                                "missing" if think is None else "invalid",
                            "source_model": request["model"], "source_request_type": request["type"],
                            "source_input_types": request.get("input_types") or [],
                            "source_output_types": request.get("output_types") or [],
                            "source_stop": request.get("stop"),
                            "source_branch_id": branch, "source_chain_id": chain_id,
                            "source_request_index": index, "source_request_path": [*path, index],
                            "source_spawn_s": spawn_at if spawn_at is not None else chain[0][1]["t"] if chain_index else None,
                            "hash_evidence": "recorded" if request["hash_ids"] else "unavailable",
                            "trace_mode": mode, "dependency_source": "reconstructed_weka" if mode == "causal" else None,
                            "dependency_revision": "0f885254c30522e58b601848ca70d5bed1662694",
                            "dependency_interval_policy": "missing_or_invalid_duration_is_zero_width"}
                if mode == "causal":
                    metadata["correlation_id"] = session
                    if parent_session is not None or chain_index:
                        metadata.update(parent_correlation_id=parent_session or own_session,
                                        branch_mode="spawn", join=False)
                causal = {"graph_id": root, "node_id": identity, "branch_id": chain_id, "root_ns": root_ns,
                          "not_before_ns": root_ns + round(at * 1e9), "dependencies": []} if mode == "causal" else None
                entry = dict(id=identity, session=session if mode == "causal" else identity,
                             source_session=root, created=_time(origin + at), input=request["in"],
                             output=request["out"], hashes=request["hash_ids"] or None, metadata=metadata,
                             causal=causal, turn_order_key=ordinal, hash_scope=root)
                rows.append(entry)
                by_index[index] = entry
                stream.append(entry)
                if ordinal:
                    previous_index, previous = chain[ordinal - 1]
                    edge(entry, by_index[previous_index], "completed", at - interval_end(previous))
                    anchored.add(entry["id"])
            streams.append(stream)
        for index, predecessors in completion_frontiers(chains).items():
            for predecessor in predecessors:
                edge(by_index[index], by_index[predecessor], "completed", 0)
        for chain, stream in zip(chains[1:], streams[1:]):
            first_index, first = chain[0]
            preceding = [(index, request) for index, request in main if index < first_index and request["t"] <= first["t"]]
            if preceding and parent_session is None:
                index, request = preceding[-1]
                launch(stream[0], by_index[index], request, first["t"])
            end = max(interval_end(request) for _, request in chain)
            joined = next((by_index[index] for index, request in main
                           if index > first_index and request["t"] + 1e-6 >= end), None)
            if joined is not None and parent_session is None:
                edge(joined, stream[-1], "completed", 0)
                for entry in stream:
                    entry["metadata"]["join"] = True
        seen_children = set()
        child_terminals = []
        entry_streams = list(streams)
        scope_end = max((interval_end(request) for _, request in normals),
                        default=0 if spawn_at is None else spawn_at)
        for outer_index, child in subagents:
            agent_id = child["agent_id"]
            if agent_id in seen_children:
                raise ValueError("duplicate AgentX subagent identity")
            seen_children.add(agent_id)
            child_branch = branch + "/" + quote(agent_id, safe="")
            nested, nested_streams, terminals, nested_end = walk(
                child["requests"], child_branch, own_session, child["t"], (*path, outer_index))
            rows.extend(nested)
            preceding = [(index, request) for index, request in main
                         if index < outer_index and request["t"] <= child["t"]]
            if preceding:
                index, request = preceding[-1]
                for stream in nested_streams:
                    launch(stream[0], by_index[index], request, child["t"])
            else:
                # A wrapper without a preceding model call inherits the nearest
                # ancestor's launch anchor, including each descendant's offset.
                entry_streams.extend(nested_streams)
            duration_ms = child.get("duration_ms")
            if duration_ms is not None:
                end = child["t"] + _number(duration_ms, "AgentX subagent duration_ms") / 1000
            else:
                end = nested_end
            scope_end = max(scope_end, child["t"])
            joined = None
            if child.get("status") != "async_launched":
                scope_end = max(scope_end, end)
                joined = next((by_index[index] for index, request in main
                               if index > outer_index and request["t"] + 1e-6 >= end), None)
                if joined is not None:
                    for terminal in terminals:
                        edge(joined, terminal, "completed", 0)
                else:
                    child_terminals.extend(terminals)
            for entry in nested:
                if entry["metadata"]["source_branch_id"] == child_branch:
                    entry["metadata"]["source_agent_id"] = agent_id
                    entry["metadata"]["source_subagent_status"] = child.get("status")
                    entry["metadata"]["source_subagent_end_s"] = end
                    entry["metadata"]["source_subagent_end_source"] = (
                        "recorded_duration" if duration_ms is not None else "inferred_request_intervals")
                    if mode == "causal":
                        entry["metadata"]["join"] = joined is not None
        terminals = [stream[-1] for stream in streams] + child_terminals
        return rows, entry_streams, terminals, scope_end

    rows, _, _, _ = walk(row["requests"], "main")
    for entry in rows:
        if mode == "causal" and entry["id"] not in anchored:
            # A retained rootless stream has an absolute source-time floor;
            # any JOIN/frontier here is a barrier, not an invented idle delay.
            for dependency in entry["causal"]["dependencies"]:
                dependency["delay_ns"] = None
    yield from sorted(rows, key=lambda entry: (entry["metadata"]["source_relative_s"],
                                               entry["metadata"]["source_request_path"]))
