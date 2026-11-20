"""Produce an aggregate-only catalogue profile from a local dataset and Run YAML."""

import argparse
import asyncio
from collections import Counter, defaultdict
from itertools import pairwise
import json
from math import ceil
from pathlib import Path

import pyarrow.parquet as pq
import yaml

from perf_benchmark.core.tokenization import ModelTokenizer
from perf_benchmark.corpus.source import analyze_source
from perf_benchmark.plugins.executor.openai_chat.content import template_messages


def summary(values):
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return None
    return {
        "n": len(ordered),
        "p50": ordered[ceil(len(ordered) * 0.5) - 1],
        "p95": ordered[ceil(len(ordered) * 0.95) - 1],
        "max": ordered[-1],
    }


def distribution(values):
    result = summary(values)
    if result is None:
        return None
    bins = Counter(value.bit_length() for value in values if value is not None)
    return {**result, "bins": sorted(bins.items())}


def input_by_turn(session_inputs):
    lengths = defaultdict(list)
    growth = defaultdict(list)
    for inputs in session_inputs:
        for ordinal, tokens in enumerate(inputs, start=1):
            lengths[ordinal].append(tokens)
        for ordinal, (previous, current) in enumerate(pairwise(inputs), start=2):
            if previous is not None and current is not None:
                growth[ordinal].append(current - previous)
    if len(lengths) < 2:
        return None
    return [
        {"turn": ordinal, "input": summary(lengths[ordinal]), "growth": summary(growth[ordinal])}
        for ordinal in sorted(lengths)
    ]


def chat_values(sessions, tokenizer):
    values = {
        key: [] for key in ("input", "output", "turns", "context", "system", "tools", "calls")
    }
    output_sources = Counter()
    session_inputs = []
    for _, requests in sessions:
        inputs = []
        for turn, request in requests:
            messages = request["messages"]
            inputs.append(
                len(tokenizer.encode_chat(template_messages(request), tools=request.get("tools")))
            )
            values["output"].append(turn.reference_output_tokens)
            if turn.reference_output_tokens is not None:
                output_sources[turn.metadata.get("reference_output_source", "normalization")] += 1
            values["context"].append(sum(message["role"] == "user" for message in messages))
            values["system"].append(
                sum(
                    len(tokenizer.encode(message["content"]))
                    for message in messages
                    if message["role"] == "system" and isinstance(message.get("content"), str)
                )
            )
            values["tools"].append(len(request.get("tools") or []))
            values["calls"].append(
                sum(len(message.get("tool_calls") or []) for message in messages)
            )
        session_inputs.append(inputs)
        values["input"].extend(inputs)
        values["turns"].append(len(inputs))
    return values, output_sources, input_by_turn(session_inputs)


def agentx_values(path):
    # Use source lengths and replay order from the prepared artifact.
    values = {"input": [], "output": [], "turns": []}
    sessions = defaultdict(dict)
    columns = ["session_id", "turn_order_key", "input_tokens", "source_output_tokens"]
    for batch in pq.ParquetFile(path).iter_batches(columns=columns):
        for row in batch.to_pylist():
            turns = sessions[row["session_id"]]
            order = row["turn_order_key"]
            if order in turns:
                raise ValueError("session has ambiguous turn order")
            turns[order] = row["input_tokens"]
            values["input"].append(row["input_tokens"])
            values["output"].append(row["source_output_tokens"])
    values["turns"] = [len(turns) for turns in sessions.values()]
    output_sources = {"trace": sum(value is not None for value in values["output"])}
    inputs = ([turns[key] for key in sorted(turns)] for turns in sessions.values())
    return values, output_sources, input_by_turn(inputs)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--tokenizer", type=Path)
    parser.add_argument(
        "--source", type=Path, help="Override the YAML with a local JSONL or Parquet file"
    )
    parser.add_argument(
        "--provenance",
        required=True,
        help="Fixture name or upstream ID, revision and split/sampling rule",
    )
    args = parser.parse_args()
    pipeline = yaml.safe_load(args.config.read_text())["pipeline"]
    normalization = pipeline["normalization"]["plugin"]
    if normalization == "agentx":
        if args.source is None:
            parser.error("AgentX requires a prepared Parquet --source")
        values, output_sources, by_turn = agentx_values(args.source)
        input_counting = "轨迹记录的输入长度"
    else:
        if args.tokenizer is None:
            parser.error("Chat profiles require a local --tokenizer")
        path = args.tokenizer.resolve()
        tokenizer = ModelTokenizer(path)
        source = {key: pipeline[key] for key in ("loader", "normalization")}
        settings = source["normalization"].setdefault("settings", {})
        settings["tokenizer_path"] = str(path)
        if args.source is not None:
            loader = source["loader"]["settings"]
            loader.update(
                dataset="parquet" if args.source.suffix == ".parquet" else "json",
                data_files=str(args.source.absolute()),
                split="train",
            )
        values, output_sources, by_turn = await analyze_source(
            source, args.config.resolve().parent, lambda sessions: chat_values(sessions, tokenizer)
        )
        input_counting = f"{path.name} chat template，指纹 {tokenizer.fingerprint[:12]}"
    if not values["input"]:
        raise ValueError("dataset produced no requests")
    print(
        json.dumps(
            {
                "source": args.provenance,
                "inputCounting": input_counting,
                "requests": len(values["input"]),
                "sessions": len(values["turns"]),
                "outputSources": output_sources,
                "metrics": {key: distribution(entries) for key, entries in values.items()},
                **({"inputByTurn": by_turn} if by_turn else {}),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
