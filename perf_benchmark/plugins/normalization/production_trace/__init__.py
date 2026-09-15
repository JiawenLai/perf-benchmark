"""Raw production trace rows to deterministic target-token snapshots."""

from datetime import datetime, timezone
from dataclasses import replace
import hashlib
import math
import random

import orjson

from perf_benchmark.core.profiles import RequestProfile
from perf_benchmark.core.causal import CausalNode, Dependency
from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.core.validation import positive_int, positive_number
from perf_benchmark.pipeline.contracts.normalization import RecordNormalizationPlugin, TurnDraft, FixedTokens
from perf_benchmark.plugins import register_plugin


def parse_settings(settings):
    if set(settings) - {"source", "tokenizer_path", "max_context_tokens", "root_interval_s", "mode"}:
        raise ValueError("unknown production-trace settings")
    if settings.get("source") not in {"qwen-bailian", "mooncake", "burstgpt", "azure-2024", "servegen", "agentx"}:
        raise ValueError("unsupported production trace source")
    if not isinstance(settings.get("tokenizer_path"), str) or not settings["tokenizer_path"]:
        raise ValueError("production-trace requires target tokenizer_path")
    positive_int(settings.get("max_context_tokens"), "max_context_tokens")
    mode = settings.get("mode", "timeline")
    if mode not in {"timeline", "causal"} or (mode == "causal" and settings["source"] != "agentx"):
        raise ValueError("causal mode requires AgentX dependency evidence")
    if settings["source"] == "agentx":
        positive_number(settings.get("root_interval_s"), "root_interval_s")
    elif "root_interval_s" in settings:
        raise ValueError("root_interval_s only applies to AgentX traces")
    return dict(settings)


def timestamp(value, scale=1, *, utc=False):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if isinstance(value, datetime):
        if value.tzinfo is None and utc:
            value = value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None:
            raise ValueError("trace timestamp requires a timezone")
        return value.astimezone(timezone.utc)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("trace timestamp must be finite and nonnegative")
    return datetime.fromtimestamp(value / scale, timezone.utc)


@register_plugin(stage="normalization", name="production-trace",
                 description="Raw production timing and lengths with target-token snapshots", settings_parser=parse_settings)
class ProductionTraceNormalization(RecordNormalizationPlugin):
    def prepare(self, ctx):
        self.tokenizer = ModelTokenizer(self.tokenizer_path, base_dir=ctx.base_dir)
        self.tokens = self.tokenizer.ordinary
        self.seed = ctx.seed
        self.identities = set()

    def normalize_record(self, record, source_order):
        source = self.settings["source"]
        if source == "agentx":
            yield from self._agentx(record, source_order)
            return
        identity = f"{source}:{source_order}"
        source_session, hashes, block_size = None, None, None
        tags = {"trace_source": source, "trace_mode": "timeline", "quality_status": "not_applicable",
                "dataset_output_policy": "fixed", "content_kind": "synthetic_tokens",
                "source_time_basis": "utc" if source == "azure-2024" else "trace_relative"}
        if source == "qwen-bailian":
            input_length, output_length = record["input_length"], record["output_length"]
            created = timestamp(record["timestamp"])
            hashes, block_size = record.get("hash_ids"), 16
            source_session = str(record["chat_id"])
            tags.update(source_branch_id=source_session, source_parent_id=str(record["parent_chat_id"]),
                        source_turn=record.get("turn"), source_type=record.get("type"))
        elif source == "mooncake":
            input_length, output_length = record["input_length"], record["output_length"]
            created = timestamp(record["timestamp"], 1000)
            hashes, block_size = record.get("hash_ids"), 512
        elif source == "burstgpt":
            input_length, output_length = record["Request tokens"], record["Response tokens"]
            created = timestamp(record["Timestamp"])
            kind = record["Log Type"]
            tags.update(source_log_type=kind, source_elapsed_s=record.get("Elapsed time"), source_model=record.get("Model"))
            if "conversation" in str(kind).lower() and record.get("Session ID") is not None:
                source_session = str(record["Session ID"])
                tags["source_branch_id"] = source_session
        elif source == "servegen":
            if set(record) & {"image_tokens", "audio_tokens", "video_tokens", "text_tokens"}:
                raise ValueError("ServeGen multimodal outputs are not supported")
            input_length, output_length = record["input_tokens"], record["output_tokens"]
            created = timestamp(record["timestamp"])
            tags.update(source_generator_request_id=record["request_id"], content_kind="statistically_synthetic")
            if "reason_ratio" in record:
                ratio = record["reason_ratio"]
                positive_number(ratio, "reason_ratio", allow_zero=True)
                if ratio > 1:
                    raise ValueError("reason_ratio exceeds one")
                tags["source_reason_ratio"] = ratio
        else:
            input_length, output_length = record["ContextTokens"], record["GeneratedTokens"]
            created = timestamp(record["TIMESTAMP"], utc=True)
        yield self._snapshot(identity, input_length, output_length, created, hashes, block_size,
                             source, source_session, tags)

    def _snapshot(self, identity, input_length, output_length, created, hashes, block_size, scope, source_session, tags):
        positive_int(input_length, "input_length")
        positive_int(output_length, "output_length")
        if input_length + output_length > self.settings["max_context_tokens"]:
            raise ValueError(f"{identity}: input plus output exceeds max_context_tokens; no truncation is performed")
        if hashes is not None and (not isinstance(hashes, list) or any(
            isinstance(item, bool) or not isinstance(item, (int, str)) for item in hashes
        )):
            raise ValueError("hash_ids must be a list of integer/string block identities")
        tags.update(source_timestamp=created.isoformat(), source_request_id=identity, prefix_blocks_known=hashes is not None,
                    source_block_size=block_size if hashes is not None else None)
        tokens = []
        path = hashlib.sha256(orjson.dumps([self.seed, scope])).digest()
        if hashes is not None:
            assert block_size is not None
            if len(hashes) > math.ceil(input_length / block_size):
                raise ValueError("hash_ids exceeds the declared input length")
            for block in hashes:
                path = hashlib.sha256(path + orjson.dumps(block)).digest()
                rng = random.Random(path)
                tokens.extend(rng.choices(self.tokens, k=min(block_size, input_length - len(tokens))))
        # Unknown suffixes are request-specific and are never represented as cache hits.
        rng = random.Random(hashlib.sha256(path + identity.encode()).digest())
        tokens.extend(rng.choices(self.tokens, k=input_length - len(tokens)))
        return TurnDraft(identity, identity, 0, {"prompt": tokens}, FixedTokens(input_length),
                        FixedTokens(output_length), input_kind="tokens", created_at=created,
                        requested_output_tokens=output_length, source_session_id=source_session,
                        metadata=tags, profile=RequestProfile(tokenizer_fingerprint=self.tokenizer.fingerprint))

    def _agentx(self, record, source_order):
        root = str(record["id"])
        if root in self.identities:
            raise ValueError("duplicate AgentX trace identity")
        self.identities.add(root)
        if record.get("hash_id_scope", "local") != "local":
            raise ValueError("AgentX requires session-local hash scope")
        block_size = record["block_size"]
        positive_int(block_size, "block_size")
        origin = source_order * self.settings["root_interval_s"]
        def walk(requests, branch):
            if not isinstance(requests, list):
                raise ValueError("AgentX requests must be a list")
            previous = None
            for index, request in enumerate(requests):
                at = request["t"]
                positive_number(at, "request t", allow_zero=True)
                if previous is not None and at < previous:
                    raise ValueError("AgentX branch timestamps are not ordered")
                previous = at
                identity = f"agentx:{root}:{branch}:{index}"
                if request["type"] == "subagent":
                    yield from walk(request["requests"], branch + "/" + str(request["agent_id"]))
                    continue
                if request["type"] not in {"n", "s"}:
                    raise ValueError("unsupported AgentX request type")
                tags = {"trace_source": "agentx", "trace_mode": "timeline", "source_branch_id": branch,
                        "source_model": request.get("model"), "source_time_basis": "synthetic_root_arrivals",
                        "source_relative_s": at, "quality_status": "not_applicable",
                        "dataset_output_policy": "fixed", "content_kind": "synthetic_tokens"}
                for key in ("api_time", "think_time", "ttft"):
                    if request.get(key) is not None:
                        positive_number(request[key], key, allow_zero=True)
                        tags["source_" + key] = request[key]
                yield self._snapshot(identity, request["in"], request["out"], timestamp(origin + at),
                                     request.get("hash_ids"), block_size, ["agentx", root], root, tags)
        if self.settings.get("mode", "timeline") == "causal":
            yield from self._agentx_causal(record, origin, block_size)
        else:
            yield from walk(record["requests"], "main")

    def _agentx_causal(self, record, origin, block_size):
        root, root_ns = str(record["id"]), round(origin * 1e9)
        branches = set()
        def walk(requests, branch, incoming=()):
            if branch in branches or not isinstance(requests, list):
                raise ValueError("duplicate AgentX branch or malformed requests")
            branches.add(branch)
            drafts, pending, last, previous_time = [], list(incoming), None, None
            for index, request in enumerate(requests):
                positive_number(request["t"], "request t", allow_zero=True)
                at = float(request["t"])
                if previous_time is not None and at < previous_time:
                    raise ValueError("AgentX branch timestamps are not ordered")
                previous_time = at
                if request["type"] == "subagent":
                    launch = list(pending)
                    if last is not None:
                        # Spawn time may overlap the parent's call; use a start edge in that case.
                        parent, source = last
                        end = source["t"] + source["api_time"] if source.get("api_time") is not None else None
                        event = "completed" if end is not None and end <= at else "started"
                        anchor = end if end is not None and event == "completed" else source["t"]
                        gap = round((at - anchor) * 1e9)
                        launch.append(Dependency(parent.turn_id, event, gap))
                    nested, terminals = walk(request["requests"], branch + "/" + str(request["agent_id"]), tuple(launch))
                    drafts.extend(nested)
                    if request.get("status") != "async_launched":
                        pending.extend(Dependency(node, "completed") for node in terminals)
                    continue
                if request["type"] not in {"n", "s"}:
                    raise ValueError("unsupported AgentX request type")
                identity = f"agentx:{root}:{branch}:{index}"
                dependencies = list(pending)
                if last is not None:
                    parent, source = last
                    gap = request.get("think_time")
                    if gap is None and source.get("api_time") is not None:
                        gap = at - source["t"] - source["api_time"]
                        if gap < 0:
                            gap = None  # Recorded overlap becomes serial without inventing an interval.
                    if gap is not None:
                        positive_number(gap, "causal recorded interval", allow_zero=True)
                    dependencies.append(Dependency(parent.turn_id, "completed", round(gap * 1e9) if gap is not None else None))
                tags = {"trace_source": "agentx", "trace_mode": "causal", "source_branch_id": branch,
                        "source_model": request.get("model"), "source_time_basis": "synthetic_root_arrivals",
                        "source_relative_s": at, "quality_status": "not_applicable", "dependency_source": "reconstructed_weka",
                        "dataset_output_policy": "fixed", "content_kind": "synthetic_tokens"}
                for key in ("api_time", "think_time", "ttft"):
                    if request.get(key) is not None:
                        positive_number(request[key], key, allow_zero=True)
                        tags["source_" + key] = request[key]
                draft = self._snapshot(identity, request["in"], request["out"], timestamp(origin + at),
                                       request.get("hash_ids"), block_size, ["agentx", root], root, tags)
                draft = replace(draft, session_id=f"agentx:{root}:{branch}", turn_order_key=index,
                                causal=CausalNode(root, identity, branch, root_ns, root_ns + round(at * 1e9), tuple(dependencies)))
                drafts.append(draft)
                last, pending = (draft, request), []
            terminals = [edge.node_id for edge in pending]
            if last is not None:
                terminals.append(last[0].turn_id)
            return drafts, terminals
        drafts, _ = walk(record["requests"], "main")
        yield from drafts
