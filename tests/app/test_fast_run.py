"""End-to-end tests for `perf-benchmark fast-run` (Rust zero-GIL fast driver + Parquet/JSON output)."""

from __future__ import annotations

import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import duckdb
import pytest
import yaml

from perf_benchmark.app.fast_run import run_fast_config
from perf_benchmark.app.main import console_main, parser


class _MockSSEHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 0:
            self.rfile.read(length)
        payload = (
            'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m",'
            '"choices":[{"index":0,"delta":{"content":"hel"},"finish_reason":null}]}\n\n'
            'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m",'
            '"choices":[{"index":0,"delta":{"content":"lo"},"finish_reason":"stop"}]}\n\n'
            'data: {"id":"1","object":"chat.completion.chunk","created":1,"model":"m",'
            '"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return


@pytest.fixture()
def mock_sse_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockSSEHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _base_config(root: Path, base_url: str, *, scheduler: dict) -> Path:
    repo_root = Path(__file__).resolve().parents[2]
    data_file = repo_root / "examples" / "data" / "openqa-sample.jsonl"
    tokenizer_dir = repo_root / "examples" / "scenarios" / "fixtures" / "tokenizer"
    cfg = {
        "name": "fast-run-unit",
        "seed": 42,
        "pipeline": {
            "loader": {
                "plugin": "hf-datasets",
                "settings": {"dataset": "json", "data_files": str(data_file), "split": "train", "batch_rows": 16},
            },
            "normalization": {
                "plugin": "openqa",
                "settings": {"tokenizer_path": str(tokenizer_dir)},
            },
            "selector": {"plugin": "all", "settings": {}},
            "executor": {
                "plugin": "openai-chat",
                "settings": {
                    "base_url": base_url,
                    "model": "m",
                    "stream": True,
                    "timeout_seconds": 15,
                    "connection_scope": "trial",
                    "api_keys": [],
                    "max_tokens": 16,
                },
            },
            "scheduler": scheduler,
            "metrics": {"plugin": "standard", "settings": {}},
            "saver": {"plugin": "sqlite", "settings": {"path": str(root / "unused.db")}},
            "exporter": {},
        },
        "observation": {"enabled": False},
    }
    cfg_path = root / "bench.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return cfg_path


def test_fast_run_cli_parser_accepts_flags():
    ns = parser().parse_args([
        "fast-run", "bench.yaml",
        "--output-dir", "out",
        "--concurrency", "16",
        "--duration", "10",
        "--header", "X-Mock-Max-Tokens:40",
        "--goodput", "ttft:1000", "tpot:50",
    ])
    assert ns.command == "fast-run"
    assert ns.concurrency == 16
    assert ns.duration == 10.0
    assert ns.header == ["X-Mock-Max-Tokens:40"]
    assert ns.goodput == {"ttft": 1000.0, "tpot": 50.0}


def test_fast_run_closed_loop_and_parquet_outputs(tmp_path: Path, mock_sse_server: str):
    cfg_path = _base_config(
        tmp_path,
        mock_sse_server,
        scheduler={
            "plugin": "turn-closed-loop",
            "settings": {"max_concurrency": 4, "stop": {"session_count": 12}, "on_exhausted": "cycle"},
        },
    )
    out_dir = tmp_path / "out_closed"
    rc = asyncio.run(run_fast_config(cfg_path, output_dir=out_dir, goodput={"ttft": 5000.0, "tpot": 500.0}))
    assert rc == 0
    assert (out_dir / "summary.json").exists()
    assert (out_dir / "requests.parquet").exists()
    assert (out_dir / "occupancy.parquet").exists()
    assert (out_dir / "trials.parquet").exists()
    assert not (tmp_path / "unused.db").exists()

    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "succeeded"
    assert summary["engine"] == "rust-fast-driver"
    m = summary["trials"][0]["windows"]["overall"]["metrics"]
    assert m["succeeded"]["value"] == 12
    assert m["failed"]["value"] == 0
    assert m["slo_attainment"]["value"] == 1.0

    con = duckdb.connect(":memory:")
    count = con.execute(f"SELECT COUNT(*) FROM read_parquet('{out_dir / 'requests.parquet'}')").fetchone()[0]
    con.close()
    assert count == 12


def test_fast_run_sweep_values_with_slo(tmp_path: Path, mock_sse_server: str):
    cfg_path = _base_config(
        tmp_path,
        mock_sse_server,
        scheduler={
            "plugin": "turn-closed-loop",
            "settings": {
                "repetitions": 1,
                "stop": {"session_count": 6},
                "on_exhausted": "cycle",
                "sweep": {
                    "axis": "max_concurrency",
                    "values": [2, 4],
                    "slo": {
                        "window": "overall",
                        "min_samples": 1,
                        "rules": [
                            {"metric": "ttft", "statistic": "p95", "op": "le", "value": "5s"},
                            {"metric": "success_rate", "statistic": "value", "op": "ge", "value": 0.99},
                        ],
                    },
                },
            },
        },
    )
    out_dir = tmp_path / "out_sweep"
    rc = console_main(["fast-run", str(cfg_path), "--output-dir", str(out_dir)])
    assert rc == 0
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    assert len(summary["trials"]) == 2
    assert all(t["slo"]["passed"] for t in summary["trials"])
