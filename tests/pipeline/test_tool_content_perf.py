"""AC7 preparation and send-rate budgets for dataset.tool_content.

AC7d send-vs-base rate 口径。Canonical executor 是 openai-chat mock。
活体测量保持 QA Mac 协议：同机 fair interleaved，默认 tool_content=send（head）
与 tip base（无 tool_content / 等价 send）交替，各 n>=3 次 succeeded trial，取中位数。
把这两列 succeeded-only workload_rps 交给 ac7d_rate_gate。AC7c 仍是 text 与 send，
由 test_client_send_rate_text_matches_send 覆盖。Responses vs Chat 采样率不对称不在本口径内。

1. rate 只取 ResultReader.metric_points(..., scope="trial", window="overall", names=("workload_rps",))
   的 statistics.value；availability 必须为 available。不得用 wall-clock 自算、不得混入 failed/cancelled Attempt。
   标准 workload_rps = completed_succeeded / window duration。
2. 每个 rate trial 的 run.status 必须为 succeeded。出现 mock TransportError / 传输失败 → 整次 trial 作废重跑
   （succeeded-only / OK-only，与 QA #60 AC7c 方法一致）。判定见 accept_workload_rps。
3. 比较对象是默认 tool_content=send（head）vs tip base（无 tool_content / 等价 send），不是 text-vs-send。
   delta = |send_median − base_median| / base_median。中位数用 statistics.median。
4. 每个臂同时报告 intra-mode CV = stdev / mean（样本标准差 / 均值，statistics.stdev / statistics.fmean，n>=3）。
   format_ac7d_report 打印 send/base 原始序列、median、delta、CV。
5. tool_content=send 热路径与准备路径 conversions == 0
   （test_default_send_preparation_never_converts + _rate 里的发压断言）。该测试保持在默认套件。
6. 准备耗时：send vs base 中位数差异 <= 3%（prep_latency_within_budget，delta <= 0.03）。
   QA #60 已约 1.8%。相对 tip 的实测仍走 QA Mac 协议。
7. 默认 send 请求体相对 tip 仍 byte-identical（#60 AC1：
   test_send_chat_fingerprint_matches_the_base_payload 与
   test_send_responses_and_completions_bodies_match_base）。本卡不重开。
8. 若 max(CV_send, CV_base) <= 0.03：delta <= 0.03 为 BLOCK；超过则 verdict=block。
9. 若 max(CV_send, CV_base) > 0.03：rate 不得单独 BLOCK 合入，verdict=warn。
   仍须 AC5–7 全绿，send_median >= base_median（低于 base 则 verdict=block），
   并且 PR/QA 报告贴出原始 rps、median、delta、CV 与 succeeded-only 声明。
10. AC7c（text vs send）采用同一 succeeded-only / workload_rps 口径，分母仍是 send 中位数。
    delta = |text_median − send_median| / send_median，判定复用 ac7d_rate_gate（text 为被比较臂，send 为基线）：
    max(CV_text, CV_send) <= 0.03 时 delta <= 0.03 为 BLOCK；max CV > 0.03 时 rate 不得单独 BLOCK（verdict=warn），
    但 text_median < send_median 仍 BLOCK。不放宽 0.03。
    test_client_send_rate_text_matches_send 若遇 TransportError 须重试该次，不得把失败 Attempt 计入序列。
    该 mock 压测的 executor connection_scope=trial（产品默认仍是 session）。session 空闲池只留 1 条连接，
    其余请求结束即关闭，10_000 请求会留下约同样数量的 TIME_WAIT 本地端口。macOS 不会把这些端口复用到下一次 trial，
    于是 text 臂的 connect 全部 TransportError。trial scope 在两条臂上都只复用并发窗口里的连接（CONCURRENCY=32）。
    CONCURRENCY 与 REQUESTS=10000 不变。succeeded-only / workload_rps 口径不变。

显式入口：bash scripts/run-tool-content-slow.sh（uv run pytest -m slow）。
"""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import subprocess
import sys
import textwrap
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest

from perf_benchmark.pipeline.coordinator import Coordinator
from perf_benchmark.pipeline.preparation import cache as preparation_cache
from perf_benchmark.pipeline.preparation import tool_content as tool_content_module
from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader


ROWS = 100_000
REQUESTS = 10_000
CONCURRENCY = 32
_RATE_SAMPLES = 3
_AC7C_REPEATS = 5
_RATE_DISCARD_LIMIT = 9
_RATE_LIMIT = 0.03
ROOT = Path(__file__).resolve().parents[2]


class _DiscardedTrial(Exception):
    """TransportError removed this trial from the succeeded-only workload_rps series."""


def intra_mode_cv(values):
    """Sample standard deviation / mean. Requires n>=3 and a positive mean."""
    series = tuple(float(value) for value in values)
    if len(series) < _RATE_SAMPLES:
        raise ValueError("intra-mode CV requires n>=3")
    mean = statistics.fmean(series)
    if mean <= 0:
        raise ValueError("intra-mode CV requires a positive mean")
    return statistics.stdev(series) / mean


def prep_latency_delta(send_median, base_median):
    send_median = float(send_median)
    base_median = float(base_median)
    if send_median < 0 or base_median <= 0:
        raise ValueError("prep medians must be positive")
    return abs(send_median - base_median) / base_median


def prep_latency_within_budget(send_median, base_median):
    """AC7d prep hard block: |send_median - base_median| / base_median <= 0.03."""
    return prep_latency_delta(send_median, base_median) <= _RATE_LIMIT


def ac7c_rate_gate(send_rates, text_rates):
    """AC7c CV gate. Baseline is send; text is the arm checked for a slowdown.

    Same rule as ac7d_rate_gate: a stable arm blocks on delta > 0.03, a noisy arm
    blocks only when the compared arm is slower than the baseline.
    """
    gate = ac7d_rate_gate(text_rates, send_rates)
    if gate["verdict"] == "warn":
        reason = (
            "noisy warn only; text_median >= send_median; "
            "paste raw rps, median, delta, CV, succeeded-only"
        )
    elif gate["max_cv"] > _RATE_LIMIT:
        reason = "noisy text_median < send_median blocks merge"
    else:
        reason = gate["reason"]
    return {
        "send": gate["base"],
        "text": gate["send"],
        "send_median": gate["base_median"],
        "text_median": gate["send_median"],
        "delta": gate["delta"],
        "cv_send": gate["cv_base"],
        "cv_text": gate["cv_send"],
        "max_cv": gate["max_cv"],
        "verdict": gate["verdict"],
        "blocks_merge": gate["blocks_merge"],
        "reason": reason,
    }


def ac7d_rate_gate(send_rates, base_rates):
    """AC7d conditional rate gate for succeeded-only workload_rps samples.

    Caller supplies n>=3 values per arm from succeeded trials only.
    """
    send = [float(value) for value in send_rates]
    base = [float(value) for value in base_rates]
    if len(send) < _RATE_SAMPLES or len(base) < _RATE_SAMPLES:
        raise ValueError("AC7d rate gate requires n>=3 succeeded trials on each arm")
    if any(value <= 0 for value in (*send, *base)):
        raise ValueError("workload_rps values must be positive")
    send_median = statistics.median(send)
    base_median = statistics.median(base)
    delta = abs(send_median - base_median) / base_median
    cv_send = intra_mode_cv(send)
    cv_base = intra_mode_cv(base)
    max_cv = max(cv_send, cv_base)
    if max_cv <= _RATE_LIMIT:
        if delta <= _RATE_LIMIT:
            verdict, reason = "pass", "stable delta <= 0.03"
        else:
            verdict, reason = "block", "stable delta > 0.03 blocks merge"
    elif send_median < base_median:
        verdict, reason = "block", "noisy send_median < base_median blocks merge"
    else:
        verdict, reason = (
            "warn",
            "noisy warn only; send_median >= base_median; paste raw rps, median, delta, CV, succeeded-only",
        )
    return {
        "send": send,
        "base": base,
        "send_median": send_median,
        "base_median": base_median,
        "delta": delta,
        "cv_send": cv_send,
        "cv_base": cv_base,
        "max_cv": max_cv,
        "verdict": verdict,
        "blocks_merge": verdict == "block",
        "reason": reason,
    }


def format_ac7d_report(report):
    """One paste line: raw rps, median, delta, CV, verdict, succeeded-only."""
    return (
        "AC7d succeeded-only workload_rps "
        f"send={report['send']} base={report['base']} "
        f"send_median={report['send_median']} base_median={report['base_median']} "
        f"delta={report['delta']} cv_send={report['cv_send']} cv_base={report['cv_base']} "
        f"verdict={report['verdict']} reason={report['reason']}"
    )


def _mentions_transport(value):
    text = value if isinstance(value, str) else f"{type(value).__name__}: {value}"
    return "TransportError" in text


def _attempt_is_transport(row):
    if row.get("error_origin") == "transport":
        return True
    error = row.get("error")
    if isinstance(error, str):
        return "TransportError" in error
    if error is None:
        return False
    return "TransportError" in json.dumps(error, default=str)


def _attempts_include_transport(reader, run_id):
    for status in ("failed", "cancelled"):
        page = reader.request_page(run_id, scope="attempt", status=status, limit=20, detail=True)
        if any(_attempt_is_transport(row) for row in page["items"]):
            return True
    return False


def _available_value(point):
    if not point or point.get("availability") != "available":
        return None
    return (point.get("statistics") or {}).get("value")


def accept_workload_rps(
    *, status, failed_attempts, cancelled_attempts, transport, availability, value,
):
    """Keep one succeeded-only workload_rps sample, or discard a TransportError trial."""
    if transport:
        raise _DiscardedTrial(
            "TransportError discarded this rate trial (succeeded-only): "
            f"run.status={status} failed_attempts={failed_attempts} "
            f"cancelled_attempts={cancelled_attempts}"
        )
    if failed_attempts is None or cancelled_attempts is None:
        raise ValueError("failed_attempts and cancelled_attempts must be available")
    if status != "succeeded" or failed_attempts != 0 or cancelled_attempts != 0:
        raise ValueError(
            "rate trial is not succeeded-only: "
            f"status={status} failed_attempts={failed_attempts} cancelled_attempts={cancelled_attempts}"
        )
    if availability != "available":
        raise ValueError(f"workload_rps availability={availability}")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        raise ValueError(f"workload_rps value={value}")
    return float(value)


def _dataset(path: Path, rows: int) -> None:
    message = {
        "messages": [
            {"role": "user", "content": "find a record"},
            {"role": "assistant", "content": "looking", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "lookup", "arguments": "{\"q\": 1}"}},
                {"id": "c2", "type": "function", "function": {"name": "search", "arguments": "raw query"}},
            ]},
            {"role": "tool", "tool_call_id": "c1", "content": "part a"},
            {"role": "tool", "tool_call_id": "c2", "content": "part b"},
            {"role": "user", "content": "thanks"},
        ],
        "tools": [
            {"type": "function", "function": {"name": "lookup", "description": "look up a record", "parameters": {}}},
            {"type": "function", "function": {"name": "search", "description": "search the record", "parameters": {}}},
        ],
        "tool_choice": "auto",
        "parallel_tool_calls": True,
    }
    with path.open("w", encoding="utf-8") as stream:
        for index in range(rows):
            row = {
                "id": f"row-{index}",
                "token_name": f"session-{index}",
                "created": "2026-01-01T00:00:00+00:00",
                **message,
            }
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")


def _measure(mode: str, source: Path, root: Path, tokenizer: Path) -> dict:
    script = textwrap.dedent(
        """
        import asyncio, gc, json, mmap, resource, sys, time
        from pathlib import Path
        from types import MappingProxyType
        import psutil
        from perf_benchmark.core.models import Run
        from perf_benchmark.pipeline.hooks import HookContext, HookRegistry
        from perf_benchmark.pipeline.context import RunContext
        from perf_benchmark.pipeline.preparation.payloads import BlobStore
        from perf_benchmark.pipeline.preparation.streaming import PreparedCorpus
        from perf_benchmark.pipeline.preparation import cache as preparation_cache
        from perf_benchmark.pipeline.preparation import tool_content as tool_content_module
        from perf_benchmark.plugins import create_registry
        from perf_benchmark.runtime.cancellation import CancellationToken
        from perf_benchmark.runtime.events import EventDispatcher

        mode, source, root, tokenizer = sys.argv[1:]
        preparation_cache.cache_root = lambda: Path(root)

        class Life:
            async def start(self, stage):
                return None
            async def finish(self, *stages, outcome, **details):
                return None

        async def main():
            before = tool_content_module.conversions
            run = Run(name=mode)
            dispatcher = EventDispatcher(run, HookRegistry(), {}, HookContext(run.id, run.name, Path(root)))
            ctx = RunContext(MappingProxyType({}), Path(root), dispatcher, CancellationToken(), BlobStore())
            registry = create_registry()
            ctx.bindings = MappingProxyType({
                "loader": registry.bind("loader", "hf-datasets", {
                    "dataset": "json", "split": "train", "data_files": [source],
                    "cache_dir": str(Path(root) / "hf"), "batch_rows": 2048,
                }),
                "normalization": registry.bind("normalization", "openai-messages", {"tokenizer_path": tokenizer}),
                "selector": registry.bind("selector", "all", {}),
            })
            ctx.tool_content = mode
            corpus = PreparedCorpus(ctx.payloads)
            started = time.perf_counter()
            await corpus.prepare(run, ctx, Life())
            elapsed = time.perf_counter() - started
            gc.collect()
            page = mmap.PAGESIZE
            for plan in corpus.plans:
                for turn in plan.turns:
                    view = corpus.payloads.view(turn.request_payload_ref)
                    for offset in range(0, len(view), page):
                        view[offset]
                    del view
            gc.collect()
            # ru_maxrss is KiB on Linux and bytes on macOS. psutil rss is bytes.
            # A stale high-water mark must not hide pages still resident.
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            current = psutil.Process().memory_info().rss
            if sys.platform != "darwin":
                current //= 1024
            rss = max(peak, current)
            print(json.dumps({
                "elapsed": elapsed,
                "rss": rss,
                "conversions": tool_content_module.conversions - before,
                "turns": corpus.turn_count,
            }))
            await corpus.close()

        asyncio.run(main())
        """
    )
    env = dict(os.environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["HF_DATASETS_OFFLINE"] = "1"
    completed = subprocess.run(
        [sys.executable, "-c", script, mode, str(source), str(root), str(tokenizer)],
        check=True, capture_output=True, text=True, env=env,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


_PREP_SAMPLES = 3


def preparation_budget(send_samples, text_samples):
    """Median RSS and elapsed. The 1.20 RSS ratio is unchanged."""
    send_rss = statistics.median(sample["rss"] for sample in send_samples)
    text_rss = statistics.median(sample["rss"] for sample in text_samples)
    send_elapsed = statistics.median(sample["elapsed"] for sample in send_samples)
    text_elapsed = statistics.median(sample["elapsed"] for sample in text_samples)
    return {
        "send_rss": send_rss,
        "text_rss": text_rss,
        "ratio": text_rss / send_rss,
        "send_elapsed": send_elapsed,
        "text_elapsed": text_elapsed,
        "extra_time": text_elapsed - send_elapsed,
        "rss_ok": text_rss <= send_rss * 1.20,
        "time_ok": text_elapsed - send_elapsed <= max(0.10 * send_elapsed, 20),
    }


@pytest.mark.slow
def test_text_preparation_stays_within_budget(tmp_path, tokenizer_path):
    """AC7b: median text RSS stays within 1.20 of median send RSS. Marked slow."""
    source = tmp_path / "rows.jsonl"
    _dataset(source, ROWS)
    # One unscored send settles a cold-process RSS floor before either scored arm.
    _measure("send", source, tmp_path / "warmup", tokenizer_path)
    send_samples, text_samples = [], []
    for index in range(_PREP_SAMPLES):
        send_samples.append(_measure("send", source, tmp_path / f"send-{index}", tokenizer_path))
        text_samples.append(_measure("text", source, tmp_path / f"text-{index}", tokenizer_path))
    assert all(sample["turns"] == ROWS and sample["conversions"] == 0 for sample in send_samples)
    assert all(sample["turns"] == ROWS and sample["conversions"] == ROWS for sample in text_samples)
    budget = preparation_budget(send_samples, text_samples)
    print(
        "AC7b "
        f"send_rss={budget['send_rss']} text_rss={budget['text_rss']} ratio={budget['ratio']:.4f} "
        f"extra_time={budget['extra_time']:.3f}s "
        f"send={send_samples} text={text_samples}"
    )
    assert budget["time_ok"]
    assert budget["rss_ok"]


def _run_config(source, base_url, database, mode, tokenizer):
    return {
        "name": f"rate-{mode}",
        "dataset": {"tool_content": mode},
        "logging": {"level": "ERROR", "stream": "stderr"},
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {
                "dataset": "json", "data_files": [str(source)], "split": "train", "batch_rows": 2048,
            }},
            "normalization": {"plugin": "openai-messages", "settings": {"tokenizer_path": str(tokenizer)}},
            "selector": {"plugin": "all", "settings": {}},
            "executor": {"plugin": "openai-chat", "settings": {
                "base_url": base_url, "model": "mock", "max_tokens": 4, "stream": False, "extra_body": {},
                # Session scope keeps one idle socket and closes the rest, so 10k requests
                # park thousands of local ports in TIME_WAIT. macOS then fails the next trial's
                # connects with TransportError. Trial scope reuses this concurrency window.
                "connection_scope": "trial",
            }},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": CONCURRENCY,
                "stop": {"session_count": REQUESTS},
                "on_exhausted": "error",
            }},
            "metrics": {"plugin": "standard", "settings": {"memory_limit": "256MB"}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(database)}},
            "exporter": {},
        },
    }


async def _serve():
    async def complete(request):
        await request.read()
        return web.json_response({
            "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        })

    app = web.Application()
    app.router.add_post("/v1/chat/completions", complete)
    server = TestServer(app)
    await server.start_server()
    return server


def _sample_rate(run, reader):
    failed = cancelled = None
    availability = None
    value = None
    transport = run.status != "succeeded" and _mentions_transport(run.error)
    try:
        trial_id = reader.trials(run.id)[0]["trial_id"]
        points = reader.metric_points(
            run.id, scope="trial", scope_id=trial_id, window="overall",
            names=("workload_rps", "failed_attempts", "cancelled_attempts"),
        )
        failed = _available_value(points.get("failed_attempts"))
        cancelled = _available_value(points.get("cancelled_attempts"))
        point = points.get("workload_rps") or {}
        availability = point.get("availability")
        value = (point.get("statistics") or {}).get("value")
    except Exception as exc:
        if transport or _mentions_transport(exc):
            raise _DiscardedTrial(f"TransportError discarded this rate trial: {exc}") from exc
        raise
    if run.status != "succeeded" or failed != 0 or cancelled != 0:
        if not transport:
            try:
                transport = _attempts_include_transport(reader, run.id) or _mentions_transport(run.error)
            except Exception as exc:
                if _mentions_transport(run.error) or _mentions_transport(exc):
                    transport = True
                else:
                    raise
    return accept_workload_rps(
        status=run.status, failed_attempts=failed, cancelled_attempts=cancelled,
        transport=transport, availability=availability, value=value,
    )


async def _rate(tmp_path, source, mode, tokenizer, monkeypatch, index):
    monkeypatch.setattr(preparation_cache, "cache_root", lambda: tmp_path / f"cache-{mode}")
    before = tool_content_module.conversions
    server = await _serve()
    database = tmp_path / f"{mode}-{index}.db"
    try:
        try:
            run = await Coordinator().execute(_run_config(
                source, str(server.make_url("")).rstrip("/"), database, mode, tokenizer,
            ), base_dir=tmp_path)
        except Exception as exc:
            if mode == "send":
                assert tool_content_module.conversions == before
            if _mentions_transport(exc):
                raise _DiscardedTrial(f"TransportError discarded this rate trial: {exc}") from exc
            raise
    finally:
        await server.close()
    if mode == "send":
        assert tool_content_module.conversions == before
    return _sample_rate(run, SQLiteResultReader(database))


def _take_rate(tmp_path, source, mode, tokenizer, monkeypatch, index, discards):
    """One succeeded-only sample. A TransportError trial is discarded and rerun."""
    while True:
        if len(discards) >= _RATE_DISCARD_LIMIT:
            raise AssertionError(
                "AC7c discarded TransportError trials without a succeeded-only "
                f"workload_rps sample for {mode}: {discards}"
            )
        try:
            return asyncio.run(_rate(tmp_path, source, mode, tokenizer, monkeypatch, index)), index + 1
        except _DiscardedTrial as discarded:
            discards.append(str(discarded))
            print(f"AC7c discard succeeded-only mode={mode} {discarded}")
            index += 1


@pytest.mark.slow
def test_client_send_rate_text_matches_send(tmp_path, tokenizer_path, monkeypatch):
    """AC7c: warm pair, then five interleaved succeeded trials. CV gate matches AC7d. Marked slow."""
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / "rate.jsonl"
    _dataset(source, REQUESTS)
    send_rates, text_rates = [], []
    send_discards, text_discards = [], []
    send_index = text_index = 0
    # Unscored pair: the first trials sit on a cold mock and are not in the median.
    _, send_index = _take_rate(
        tmp_path, source, "send", tokenizer_path, monkeypatch, send_index, send_discards,
    )
    _, text_index = _take_rate(
        tmp_path, source, "text", tokenizer_path, monkeypatch, text_index, text_discards,
    )
    for _ in range(_AC7C_REPEATS):
        value, send_index = _take_rate(
            tmp_path, source, "send", tokenizer_path, monkeypatch, send_index, send_discards,
        )
        send_rates.append(value)
        value, text_index = _take_rate(
            tmp_path, source, "text", tokenizer_path, monkeypatch, text_index, text_discards,
        )
        text_rates.append(value)
    record = ac7c_rate_gate(send_rates, text_rates)
    record["succeeded_only"] = True
    record["discards"] = {"send": send_discards, "text": text_discards}
    print(f"AC7c {record}")
    assert not record["blocks_merge"]


def test_default_send_preparation_never_converts(tmp_path, tokenizer_path):
    """AC7d hard block: default send preparation conversions == 0. Stays in the default suite."""
    source = tmp_path / "stable.jsonl"
    _dataset(source, 2_000)
    first = _measure("send", source, tmp_path / "a", tokenizer_path)
    second = _measure("send", source, tmp_path / "b", tokenizer_path)
    assert first["conversions"] == 0 and second["conversions"] == 0
    assert first["turns"] == 2_000 and second["turns"] == 2_000
    print(f"AC7d send prep {first['elapsed']:.3f}s rss={first['rss']} and {second['elapsed']:.3f}s rss={second['rss']}")


@pytest.mark.parametrize("send,base,verdict", [
    ([100, 100, 100], [100, 100, 100], "pass"),
    ([103, 103, 103], [100, 100, 100], "pass"),
    ([104, 104, 104], [100, 100, 100], "block"),
    ([104, 104, 104], [97, 100, 103], "block"),
    ([120, 150, 90], [100, 130, 70], "warn"),
    ([100, 100, 100], [96, 100, 104], "warn"),
    ([70, 100, 40], [100, 130, 70], "block"),
])
def test_ac7d_rate_gate(send, base, verdict):
    report = ac7d_rate_gate(send, base)
    assert report["verdict"] == verdict
    assert report["blocks_merge"] is (verdict == "block")
    if verdict == "warn":
        assert report["max_cv"] > _RATE_LIMIT
        assert report["send_median"] >= report["base_median"]
    text = format_ac7d_report(report)
    assert "succeeded-only" in text and "workload_rps" in text
    assert f"verdict={verdict}" in text
    assert "send_median=" in text and "cv_send=" in text and "cv_base=" in text


def test_ac7c_mock_reuses_the_concurrency_window():
    """Stock AC7c load stays 32 x 10000 and reuses trial connections on both arms."""
    config = _run_config("rows.jsonl", "http://127.0.0.1:9", "rate.db", "text", "tokenizer")
    settings = config["pipeline"]["executor"]["settings"]
    scheduler = config["pipeline"]["scheduler"]["settings"]
    assert settings["connection_scope"] == "trial"
    assert config["pipeline"]["executor"]["plugin"] == "openai-chat"
    assert scheduler["max_concurrency"] == CONCURRENCY == 32
    assert scheduler["stop"]["session_count"] == REQUESTS == 10_000
    send = _run_config("rows.jsonl", "http://127.0.0.1:9", "rate.db", "send", "tokenizer")
    assert send["pipeline"]["executor"]["settings"]["connection_scope"] == "trial"


def test_ac7c_rate_gate_follows_the_cv_rule():
    mac = ac7c_rate_gate(
        [1635.23, 1879.80, 1318.87],
        [1737.80, 1816.72, 1359.71],
    )
    assert mac["max_cv"] > _RATE_LIMIT
    assert mac["delta"] > _RATE_LIMIT
    assert mac["text_median"] >= mac["send_median"]
    assert mac["verdict"] == "warn"
    assert mac["blocks_merge"] is False
    slower = ac7c_rate_gate([100, 130, 70], [70, 100, 40])
    assert slower["verdict"] == "block"
    assert ac7c_rate_gate([100, 100, 100], [104, 104, 104])["verdict"] == "block"
    assert ac7c_rate_gate([100, 100, 100], [102, 102, 102])["verdict"] == "pass"


def test_preparation_rss_budget_uses_medians_at_one_point_two():
    send = [{"rss": 653, "elapsed": 27.0}, {"rss": 797, "elapsed": 21.0}, {"rss": 780, "elapsed": 24.0}]
    text = [{"rss": 889, "elapsed": 30.0}, {"rss": 888, "elapsed": 24.0}, {"rss": 890, "elapsed": 28.0}]
    budget = preparation_budget(send, text)
    assert budget["send_rss"] == 780
    assert budget["text_rss"] == 889
    assert budget["rss_ok"]
    assert budget["time_ok"]
    low = preparation_budget(
        [{"rss": 653, "elapsed": 20.0}, {"rss": 640, "elapsed": 20.0}, {"rss": 660, "elapsed": 20.0}],
        [{"rss": 889, "elapsed": 24.0}, {"rss": 888, "elapsed": 24.0}, {"rss": 890, "elapsed": 24.0}],
    )
    assert not low["rss_ok"]


def test_ac7d_rate_gate_requires_three_succeeded_samples():
    with pytest.raises(ValueError, match="n>=3"):
        ac7d_rate_gate([1, 1], [1, 1, 1])


@pytest.mark.parametrize("send,base,ok", [
    (100, 100, True),
    (103, 100, True),
    (97, 100, True),
    (104, 100, False),
    (96, 100, False),
])
def test_prep_latency_budget_is_three_percent(send, base, ok):
    assert prep_latency_within_budget(send, base) is ok
    assert (prep_latency_delta(send, base) <= _RATE_LIMIT) is ok


def test_accept_workload_rps_keeps_succeeded_only_samples():
    assert accept_workload_rps(
        status="succeeded", failed_attempts=0, cancelled_attempts=0,
        transport=False, availability="available", value=12.5,
    ) == 12.5
    with pytest.raises(_DiscardedTrial, match="TransportError"):
        accept_workload_rps(
            status="failed", failed_attempts=1, cancelled_attempts=0,
            transport=True, availability="available", value=12.5,
        )
    with pytest.raises(_DiscardedTrial, match="succeeded-only"):
        accept_workload_rps(
            status="succeeded", failed_attempts=1, cancelled_attempts=0,
            transport=True, availability="available", value=12.5,
        )
    with pytest.raises(ValueError, match="not succeeded-only"):
        accept_workload_rps(
            status="succeeded", failed_attempts=1, cancelled_attempts=0,
            transport=False, availability="available", value=12.5,
        )
    with pytest.raises(ValueError, match="availability"):
        accept_workload_rps(
            status="succeeded", failed_attempts=0, cancelled_attempts=0,
            transport=False, availability="unavailable", value=None,
        )


def test_ac7d_protocol_text_matches_the_locked_rule():
    text = __doc__
    for fragment in (
        'ResultReader.metric_points(..., scope="trial", window="overall", names=("workload_rps",))',
        "statistics.value",
        "availability",
        "available",
        "wall-clock",
        "failed/cancelled Attempt",
        "run.status",
        "succeeded",
        "TransportError",
        "succeeded-only",
        "OK-only",
        "tool_content=send",
        "fair interleaved",
        "tip base",
        "delta = |send_median − base_median| / base_median",
        "intra-mode CV = stdev / mean",
        "statistics.stdev / statistics.fmean",
        "n>=3",
        "conversions == 0",
        "test_default_send_preparation_never_converts",
        "prep_latency_within_budget",
        "delta <= 0.03",
        "byte-identical",
        "max(CV_send, CV_base) <= 0.03",
        "max(CV_send, CV_base) > 0.03",
        "send_median >= base_median",
        "test_client_send_rate_text_matches_send",
        "openai-chat",
        "uv run pytest -m slow",
    ):
        assert fragment in text, fragment


def _marked_slow(fn):
    marks = getattr(fn, "pytestmark", [])
    if not isinstance(marks, list):
        marks = [marks]
    return any(getattr(mark, "name", None) == "slow" for mark in marks)


def _collect(args):
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", *args],
        cwd=ROOT, check=False, capture_output=True, text=True, timeout=180,
    )
    output = completed.stdout + "\n" + completed.stderr
    if completed.returncode != 0:
        raise AssertionError(output)
    return output


def _collected(output):
    return {
        line.strip()
        for line in output.splitlines()
        if "::test_" in line and "deselected" not in line.lower()
    }


def test_ac7_slow_gates_stay_out_of_the_default_suite():
    """Collect-only: AC7b/c stay slow; never_converts stays in the default suite."""
    assert _marked_slow(test_text_preparation_stays_within_budget)
    assert _marked_slow(test_client_send_rate_text_matches_send)
    assert not _marked_slow(test_default_send_preparation_never_converts)
    assert not _marked_slow(test_ac7d_rate_gate)
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "-m 'not slow'" in pyproject
    assert "large preparation and send-rate measurements; run with pytest -m slow" in pyproject
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "uv run pytest -m slow -q" in readme
    assert "scripts/run-tool-content-slow.sh" in readme
    assert "test_text_preparation_stays_within_budget" in readme
    assert "test_client_send_rate_text_matches_send" in readme
    assert "AC7b" in readme and "AC7c" in readme
    script = ROOT / "scripts" / "run-tool-content-slow.sh"
    script_text = script.read_text(encoding="utf-8")
    assert "uv run pytest -m slow" in script_text
    assert "tests/pipeline/test_tool_content_perf.py" in script_text
    assert os.access(script, os.X_OK)
    slow = _collected(_collect([
        "tests/pipeline/test_tool_content_perf.py", "--collect-only", "-q",
        "-o", "addopts=", "-m", "slow", "-p", "no:cacheprovider",
    ]))
    slow_names = {node.rsplit("::", 1)[-1] for node in slow}
    assert "test_text_preparation_stays_within_budget" in slow_names
    assert "test_client_send_rate_text_matches_send" in slow_names
    assert "test_default_send_preparation_never_converts" not in slow_names
    assert len(slow_names) >= 2
    default = _collect([
        "tests/pipeline/test_tool_content_perf.py", "--collect-only", "-q", "-p", "no:cacheprovider",
    ])
    default_names = {node.rsplit("::", 1)[-1] for node in _collected(default)}
    assert "test_default_send_preparation_never_converts" in default_names
    assert any(name.startswith("test_ac7d_rate_gate") for name in default_names)
    assert "test_text_preparation_stays_within_budget" not in default_names
    assert "test_client_send_rate_text_matches_send" not in default_names
    assert "deselected" in default
