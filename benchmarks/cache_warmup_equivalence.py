"""Compare pinned original source functions with our actual preparation pipeline.

The external AISBench CLI and real tokenizer/model are not executed. The original
dataset assembly, prefix_test branch and request-body builder are executed from
their unmodified ASTs. Only input sampling, process/HTTP transport and metrics I/O
are replaced by explicit deterministic test boundaries. No latency comparison.
"""

import argparse
import ast
import asyncio
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import aiohttp

from benchmarks.cache_warmup_mock import (
    FIRST_RANK, SECOND_RANK, OTHER_NODE, RANKS, StatefulCacheMock,
    _input_tokens, config, token_rows, write_rows,
)
from perf_benchmark.app.main import execute_config
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader, archive


UPSTREAM_SHA = "ac06bd619726663ac8c7b0c84c9b3cdbb041b062"
AISBENCH_SHA = "0317fdeec7d0fe186657e9d843cb4a6a860731ca"


def source_nodes(path, names, *, parent=None):
    tree = ast.parse(path.read_text())
    body = tree.body if parent is None else next(
        node.body for node in tree.body if isinstance(node, ast.ClassDef) and node.name == parent)
    nodes = [node for node in body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name in names]
    assert {node.name for node in nodes} == set(names)
    return nodes


def compile_nodes(nodes, path):
    future = ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0)
    return compile(ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[])), str(path), "exec")


def original_dataset(upstream, directory, dp, count):
    """Fixed sampling oracle; original source owns stitching, DP copies and JSONL."""
    path = upstream / "generate_dataset.py"
    namespace = {"os": os, "json": json, "logging": logging, "tqdm": None}
    def samples(_tokenizer, length, number, prefix):
        assert (length, number) == ((8, 2) if prefix else (1, count))
        return ["ABCDEFGH", "IJKLMNOP"] if prefix else ["z"] * number
    namespace.update(create_dataset=samples,
                     generate_unique_tokens=lambda _path, _seed, _n, number: [chr(97 + i) + "xy" for i in range(number)])
    exec(compile_nodes(source_nodes(path, {"create_multi_prefix_dataset", "write_data"}), path), namespace)
    prefix_path, full_path = namespace["create_multi_prefix_dataset"](
        "/fixture/tokenizer", 12, count, str(directory), 1, dp, 2 / 3, 1, 2)
    def read(name):
        return [json.loads(line)["question"] for line in Path(name).read_text().splitlines()]
    return Path(prefix_path), Path(full_path), read(prefix_path), read(full_path)


def original_body_builder(aisbench):
    path = aisbench / "ais_bench/benchmark/models/api_models/vllm_custom_api_chat.py"
    namespace = {}
    exec(compile_nodes(source_nodes(path, {"get_request_body"}, parent="VLLMCustomAPIChat"), path), namespace)
    model = SimpleNamespace(model="mock", stream=True, generation_kwargs={"temperature": 0, "ignore_eos": True})
    async def build(text, maximum):
        return await namespace["get_request_body"](model, text, maximum, SimpleNamespace())
    return build


async def run_original(upstream, build_body, prefix_path, full_path, dp, routes):
    """Execute original prefix_test control flow; replace the external process boundary."""
    mock = StatefulCacheMock(routes=routes, capacity=512)
    stages, scrapes = [], []
    current = {}
    path = upstream / "aisbench_test.py"
    main = next(node for node in ast.parse(path.read_text()).body
                if isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'")
    branch = next(node for node in main.body if isinstance(node, ast.If)
                  and ast.unparse(node.test) == "dataset_type == 'prefix_cache'")
    loop = asyncio.get_running_loop()
    async with mock.listen() as (url, _targets):
        async with aiohttp.ClientSession() as client:
            async def send():
                rows = [json.loads(line)["question"] for line in current["source"].read_text().splitlines()]
                stages.append({**current, "source": current["source"].name, "requests": len(rows)})
                # Serialize both clients for a deterministic cache oracle. The
                # source-selected concurrency is captured, not benchmarked.
                for text in rows:
                    body = await build_body(text, current["max_tokens"])
                    async with client.post(url + "/v1/chat/completions", json=body) as response:
                        response.raise_for_status()
                        await response.read()
            def run_process(*_args, **_kwargs):
                asyncio.run_coroutine_threadsafe(send(), loop).result(timeout=20)
            def configure(concurrency, maximum, request_rate_param=None):
                current.update(concurrency=int(concurrency), max_tokens=int(maximum),
                               request_rate_argument=request_rate_param)
            def metrics(_targets):
                scrapes.append(len(mock.requests))
                return (), (), (), ()
            namespace = dict(dataset_type="prefix_cache", prefix_test=True, POD_INFO=[], HOST_IP="mock",
                HOST_PORT="0", prefix_num=2, dp=dp, concurrency="1", output_len=3,
                src_file_prefix=prefix_path, src_file_data=full_path, dst_dir="unused", npu_num=1,
                repeat_rate=2 / 3, logging=logging, ais_bench_cmd="captured-original-process-boundary",
                modify_aisbench_api=configure, generate_test_dataset=lambda source, _dst: current.update(source=source),
                get_pod_metrics_info=metrics, cal_prefix_hit_info=lambda *_args: None,
                save_result=lambda *_args: None, subprocess=SimpleNamespace(run=run_process))
            await asyncio.to_thread(exec, compile_nodes([branch], path), namespace)
    warm_count = stages[0]["requests"]
    assert scrapes == [0, warm_count, warm_count, len(mock.requests)]
    return mock.requests[:warm_count], mock.requests[warm_count:], stages, scrapes


async def run_ours(directory, full, *, mode, prefix_tokens, routes):
    source, database = directory / "ours.jsonl", directory / "ours.sqlite"
    if mode == "token_prefix":
        # The deterministic server template is the token oracle. Supplying its
        # resulting IDs explicitly makes the two formal decoder inputs equal.
        prompts = [list(_input_tokens("chat", {"messages": [{"role": "user", "content": text}]}))
                   for text in full]
        write_rows(source, token_rows(prompts))
        policy = {"source": mode, "tokens": prefix_tokens, "max_requests": 2}
    else:
        write_rows(source, [{"id": str(i), "token_name": str(i), "created": "2026-11-14T00:00:00Z",
                             "messages": [{"role": "user", "content": text}], "input_tokens": 21}
                            for i, text in enumerate(full)])
        policy = {"source": mode, "sessions": 2}
    mock = StatefulCacheMock(routes=(FIRST_RANK, *routes), capacity=512)
    async with mock.listen() as (url, targets):
        cfg = config(source, database, url, targets, cache_warmup=policy, sessions=len(full))
        cfg["hooks"] = {"events": {"trial.before_start": [
            {"hook": "request-parameters", "settings": {"parameters": {"temperature": 0}}},
        ]}}
        if mode == "first_turns":
            cfg["pipeline"]["normalization"] = {"plugin": "openai-messages"}
            cfg["pipeline"]["executor"]["plugin"] = "openai-chat"
            cfg["pipeline"]["executor"]["settings"]["max_tokens"] = 3
        with redirect_stdout(StringIO()):
            run = await execute_config(cfg, directory)
    assert run.status == "succeeded", run.error
    reader = SQLiteResultReader(database)
    assert len(tuple(reader.iter_turn_records(run.id))) == len(full)
    trial = reader.trials(run.id)[0]
    fact = trial["metadata"]["preparation"]["cache_warmup"]
    assert fact["succeeded_requests"] == 2
    assert mock.scrapes == {target: [3, 3 + len(full)] for target in RANKS}
    warm, formal = mock.requests[1:3], mock.requests[3:]
    assert all(item.body["cache_salt"] == formal[0].body["cache_salt"] for item in warm + formal)
    assert mock.requests[0].body["cache_salt"] != formal[0].body["cache_salt"]
    points = reader.metric_points(run.id, scope="trial", scope_id=trial["trial_id"], window="overall")
    assert points["prefix_cache_hit_tokens"]["statistics"]["value"] == sum(item.local_hits for item in formal)
    return warm, formal, mock.scrapes, fact


def summarize(warm, formal):
    return {"warm_requests": len(warm), "warm_input_tokens": [item.input_tokens for item in warm],
            "warm_output_budget": [item.body["max_tokens"] for item in warm],
            "formal_local_hits": [item.local_hits for item in formal],
            "formal_queries": sum(item.input_tokens for item in formal),
            "formal_hits": sum(item.local_hits for item in formal),
            "formal_output_budget": [item.body["max_tokens"] for item in formal]}


async def check_case(root, upstream, build_body, name, *, mode, dp=1, skew=False):
    directory = root / name
    directory.mkdir()
    count = 6 if dp > 1 else 4
    prefix_path, full_path, prefixes, full = original_dataset(upstream, directory, dp, count)
    prefix_tokens = 15  # role + opening JSON quote + eight content tokens, before the closing template.
    ranks = (FIRST_RANK, SECOND_RANK, OTHER_NODE)
    formal_routes = tuple(rank for rank in ranks for _ in range(2)) if dp > 1 else (FIRST_RANK,) * count
    old_warm_routes = (FIRST_RANK,) * len(prefixes) if dp == 1 or skew else ranks * 2
    new_warm_routes = (FIRST_RANK, FIRST_RANK) if dp == 1 or skew else (FIRST_RANK, SECOND_RANK)
    old_warm, old_formal, stages, old_scrapes = await run_original(
        upstream, build_body, prefix_path, full_path, dp, old_warm_routes + formal_routes)
    new_warm, new_formal, new_scrapes, fact = await run_ours(
        directory, full, mode=mode, prefix_tokens=prefix_tokens, routes=new_warm_routes + formal_routes)
    old_tokens = [_input_tokens(item.protocol, item.body) for item in old_formal]
    new_tokens = [_input_tokens(item.protocol, item.body) for item in new_formal]
    assert old_tokens == new_tokens
    assert [item.body["max_tokens"] for item in old_formal] == [item.body["max_tokens"] for item in new_formal]
    before, after = summarize(old_warm, old_formal), summarize(new_warm, new_formal)
    equal = before["formal_local_hits"] == after["formal_local_hits"]
    assert equal == (mode == "token_prefix" and (dp == 1 or skew)), (name, before, after)
    expected = {
        "aligned_decoder_dp1": ([12] * 4, [12] * 4),
        "same_chat_first_turns": ([12] * 4, [20, 20, 12, 12]),
        # A different content prefix can still reuse the four-token role block.
        "dp3_spread": ([12] * 6, [12, 4, 4, 12, 0, 4]),
        "dp3_skew": ([12, 12, 0, 4, 0, 4], [12, 12, 0, 4, 0, 4]),
    }
    assert (before["formal_local_hits"], after["formal_local_hits"]) == expected[name], (name, before, after)
    assert stages[0]["concurrency"] == (2 if dp == 1 else dp)
    assert stages[0]["max_tokens"] == 1
    assert stages[0]["request_rate_argument"] == "0" and stages[1]["request_rate_argument"] is None
    return {"case": name, "formal_decoder_inputs_equal": True, "mock_formal_local_hits_equal": equal,
            "original": before, "ours": after, "source_selected_concurrency": stages[0]["concurrency"],
            "original_snapshot_request_counts": old_scrapes, "our_snapshot_request_counts": new_scrapes,
            "our_extra_service_requests": 1, "our_input_evidence": fact["input_evidence"]}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--aisbench", type=Path, required=True)
    args = parser.parse_args()
    for path, revision in ((args.upstream, UPSTREAM_SHA), (args.aisbench, AISBENCH_SHA)):
        actual = subprocess.check_output(["git", "-C", str(path), "rev-parse", "HEAD"], text=True).strip()
        if actual != revision:
            raise ValueError(f"unexpected source revision for {path}: {actual}")
    files = [args.upstream / name for name in ("generate_dataset.py", "aisbench_test.py")]
    files.append(args.aisbench / "ais_bench/benchmark/models/api_models/vllm_custom_api_chat.py")
    for path in files:
        root = args.upstream if path.is_relative_to(args.upstream) else args.aisbench
        committed = subprocess.check_output(["git", "-C", str(root), "show", f"HEAD:{path.relative_to(root)}"])
        if path.read_bytes() != committed:
            raise ValueError(f"source file differs from its pinned commit: {path}")
    provenance = {str(path): sha256(path.read_bytes()).hexdigest() for path in files}
    build_body = original_body_builder(args.aisbench)
    with TemporaryDirectory(prefix="cache-equivalence-runs-") as temporary:
        root = Path(temporary)
        sealing = root / "sealing"
        sealing.mkdir()
        cases = []
        # Keep interrupted test artifacts separate from the user's Run archives.
        with patch.object(archive, "_sealing_root", lambda: sealing):
            for name, mode, dp, skew in (
                ("aligned_decoder_dp1", "token_prefix", 1, False),
                ("same_chat_first_turns", "first_turns", 1, False),
                ("dp3_spread", "token_prefix", 3, False),
                ("dp3_skew", "token_prefix", 3, True),
            ):
                cases.append(await check_case(root, args.upstream, build_body, name, mode=mode, dp=dp, skew=skew))
    print(json.dumps({"upstream_sha": UPSTREAM_SHA, "aisbench_source_sha": AISBENCH_SHA,
        "source_sha256": provenance, "cases": cases,
        "boundary": "source-function differential plus real perf-benchmark pipeline; fixed template mock; no AISBench CLI, real tokenizer, GPU or latency acceptance"}, indent=2))


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    sys.exit(asyncio.run(main()))
