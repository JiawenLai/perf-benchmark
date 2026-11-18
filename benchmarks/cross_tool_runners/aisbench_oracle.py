"""Regenerate the pinned, independent AISBench report fixtures from synthetic wire facts."""

from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing
import subprocess
import sys
import tarfile
import tempfile
from contextlib import nullcontext
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .aisbench_tables import read_native_tables
else:
    from aisbench_tables import read_native_tables

REVISION = "5205238fbaaff7dfb1894c5f7745cc1eae00529b"
PROJECT = Path(__file__).resolve().parents[2]
FIXTURES = PROJECT / "tests/performance/fixtures/aisbench_parity"
TOKENIZER = PROJECT / "examples/scenarios/fixtures/tokenizer"


class Wire:
    """Only the transport and monotonic clock are synthetic. AISBench parses these bytes."""

    def __init__(self, attempts):
        self.attempts = attempts
        self.position = 0
        self.now = attempts[0]["start_ns"]
        self.response = None

    def perf_counter(self):
        return self.now / 1_000_000_000

    def post(self, **_kwargs):
        self.response = self.attempts[self.position]
        self.position += 1
        if self.response["events"][0]["kind"] == "transport_error":
            # Native generate() clears time_points and records the next start
            # before it re-enters post().
            self.transport_error()
        self.status = 503 if self.response["events"][0]["kind"] == "http_error" else 200
        self.reason = "OK" if self.status == 200 else "fixture failure"
        return nullcontext(self)

    def transport_error(self):
        if self.position < len(self.attempts):
            self.now = self.attempts[self.position]["start_ns"]
        raise ConnectionError("fixture retry")

    def payload(self, event):
        kind = event["kind"]
        if kind == "transport_error":
            self.transport_error()
        if kind == "done":
            return "[DONE]"
        if "payload" in event:
            if not isinstance(event["payload"], dict):
                raise ValueError("Recorded response payload must be a JSON object")
            return json.dumps(event["payload"])
        if kind == "role":
            payload = {"choices": [{"delta": {"role": "assistant"}}]}
        elif kind == "content":
            delta = {"content": event.get("text", "x")}
            if "reasoning" in event:
                delta["reasoning_content"] = event["reasoning"]
            payload = {"choices": [{"delta": delta}]}
        elif kind == "response":
            payload = {"choices": [{"message": {"content": "x"}}]}
        elif kind == "usage":
            payload = {"choices": []}
        else:
            raise ValueError(f"Unexpected response frame {kind!r}")
        if "usage" in event:
            payload["usage"] = event["usage"]
        return json.dumps(payload)

    @property
    async def content(self):
        for at, events in groupby(self.response["events"], key=lambda e: e["time_ns"]):
            self.now = at
            yield "".join(f"{e.get('sse_prefix', '')}data: {self.payload(e)}\n\n" for e in events).encode()

    async def text(self):
        event, = self.response["events"]
        self.now = event["time_ns"]
        return self.payload(event)


async def record_details(case, folder):
    from ais_bench.benchmark.models import output
    from ais_bench.benchmark.models.api_models.vllm_custom_api_chat import VLLMCustomAPIChat
    from ais_bench.benchmark.openicl.icl_inferencer.output_handler.db_utils import init_db, save_numpy_to_db

    requests = case["requests"]
    stream, = {r["stream"] for r in requests}
    model = VLLMCustomAPIChat(path=str(TOKENIZER), model="oracle", stream=stream)
    (folder / "db_data").mkdir(parents=True)
    db = init_db(str(folder / "db_data" / "points.db"))
    raw = {}
    try:
        with (folder / "fixture_details.jsonl").open("w", encoding="utf-8") as details:
            for turn_id, group in groupby(requests, key=lambda r: r["turn_id"]):
                attempts = list(group)
                wire = Wire(attempts)
                model.retry = len(attempts)
                result = output.RequestOutput(perf_mode=True)
                prompt = attempts[0].get("input", "x")
                with patch.object(output, "time", SimpleNamespace(perf_counter=wire.perf_counter)):
                    await model.generate(prompt, 32, result, session=wire)
                record = result.get_metrics()
                final = attempts[-1]
                if wire.position != len(attempts) or record["success"] != final.get("native_success", final["success"]):
                    raise RuntimeError(f"Native outcome disagrees with attempt fixture for {turn_id}")
                if record["success"] and (record["input_tokens"], record["output_tokens"]) != (
                    final["input_tokens"], final["output_tokens"],
                ):
                    raise RuntimeError(f"Native usage disagrees with fixture for {turn_id}")
                raw[turn_id] = {
                    "success": record["success"], "input_tokens": record["input_tokens"],
                    "output_tokens": record["output_tokens"], "time_points_s": record["time_points"].tolist(),
                }
                row_id = save_numpy_to_db(db, record["time_points"])
                record.update(id=turn_id, time_points={"__db_ref__": row_id}, db_name="points.db")
                details.write(json.dumps(record) + "\n")
            db.commit()
    finally:
        db.close()
    return stream, raw


def generate(cases, root):
    from ais_bench.benchmark.calculators import DefaultPerfMetricCalculator, StablePerfMetricCalculator
    from ais_bench.benchmark.summarizers.default_perf import DefaultPerfSummarizer
    from ais_bench.benchmark.utils.logging.exceptions import AISBenchDataContentError
    from mmengine import ConfigDict

    expected = {"revision": REVISION, "cases": {}, "native_errors": {}, "request_outputs": {}}
    for name, case in cases.items():
        work = root / name
        folder = work / "performances/mock-chat"
        stream, expected["request_outputs"][name] = asyncio.run(record_details(case, folder))
        cfg = ConfigDict(
            work_dir=str(work),
            models=[dict(attr="service", summarizer_abbr="mock-chat", path=str(TOKENIZER),
                         batch_size=case["max_concurrency"], stream=stream)],
            datasets=[dict(type="fixed", abbr="fixture", infer_cfg=dict(inferencer="fixed"))],
        )
        stages = {}
        for stage, cls in (("total", DefaultPerfMetricCalculator), ("stable", StablePerfMetricCalculator)):
            try:
                DefaultPerfSummarizer(cfg, ConfigDict(type=cls)).summarize()
            except AISBenchDataContentError as exc:
                # Only known native no-result outcomes qualify as an absent stage.
                if exc.error_code_str == "CALC-DATA-002" and stage == "stable":
                    pass
                elif exc.error_code_str == "SUMM-MTRC-001" and not any(r["success"] for r in case["requests"]):
                    pass
                else:
                    raise
                expected["native_errors"].setdefault(name, {})[stage] = exc.error_code_str
                stages[stage] = None
            else:
                table = read_native_tables(folder / "fixture.json")
                if set(table) != {stage}:
                    raise RuntimeError(f"Native {stage} calculator produced {sorted(table)}")
                stages.update(table)
        expected["cases"][name] = stages
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aisbench-checkout", required=True, type=Path)
    parser.add_argument("--cases", type=Path, default=FIXTURES / "cases.json",
                        help="frozen attempts, event times and optional native prompt / response JSON")
    parser.add_argument("--output", type=Path, help="defaults to expected.json next to the cases file")
    parser.add_argument("--check", action="store_true", help="fail if recomputation differs, without writing")
    args = parser.parse_args()
    output_path = args.output or args.cases.with_name("expected.json")
    cases = json.loads(args.cases.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # git archive ignores the checkout's HEAD and any local source modifications.
        archive = root / "aisbench.tar"
        subprocess.run(["git", "-C", str(args.aisbench_checkout), "archive",
                        "-o", str(archive), REVISION, "ais_bench"], check=True)
        with tarfile.open(archive) as tar:
            tar.extractall(root, filter="data")
        sys.path.insert(0, str(root))
        import ais_bench
        if not Path(ais_bench.__file__).is_relative_to(root):
            raise RuntimeError("AISBench imported from outside the pinned Git archive")
        # The official loader creates worker processes. fork inherits the pinned
        # source path and the local tokenizer. One native SQLite shard fixes row order.
        multiprocessing.set_start_method("fork")
        result = generate(cases, root / "runs")
    serialized = json.dumps(result, allow_nan=False, indent=2, ensure_ascii=False) + "\n"
    if args.check:
        if output_path.read_text(encoding="utf-8") != serialized:
            raise SystemExit(f"Native oracle differs from {output_path}")
    else:
        output_path.write_text(serialized, encoding="utf-8")


if __name__ == "__main__":
    main()
