from __future__ import annotations

import json
import hashlib
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.e2e
CHAT_MODEL = os.getenv("PERF_OLLAMA_CHAT_MODEL", "qwen3.5:0.8b")
EMBEDDING_MODEL = os.getenv("PERF_OLLAMA_EMBEDDING_MODEL", "all-minilm")
AUDIO_MODEL = os.getenv("PERF_OLLAMA_AUDIO_MODEL", "gabegoodhart/granite4.1-speech:2b")
AUDIO_FIXTURE = Path(__file__).parents[1] / "fixtures/e2e/hello.wav"


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _chat_row(request_id: str, content: str, *, created: str = "2026-01-01T00:00:00Z") -> dict:
    return {
        "id": request_id,
        "token_name": "e2e-user",
        "created": created,
        "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        "messages": [{"role": "user", "content": content}],
        "request_body": {
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 2,
        },
        "max_tokens": 2,
    }


_EXPORTER_PLUGINS = {
    "html": "html-exporter",
    "csv": "csv-exporter",
    "xlsx": "xlsx-exporter",
    "requests-csv": "requests-csv-exporter",
}


def _workload_activation(trials: dict, warmup: dict | None) -> dict:
    kind = trials.get("kind", "closed-loop")
    measured = trials.get("measured_candidates_count", 1)
    warmup_config = warmup or {"kind": "disabled"}
    concurrencies = trials.get("concurrencies", 1)
    if isinstance(concurrencies, (list, tuple)):
        concurrencies = concurrencies[0]

    if kind in {"closed-loop", "fixed-concurrency"}:
        return {
            "name": "load",
            "plugin": "fixed-concurrency",
            "config": {
                "concurrency": concurrencies,
                "measured_candidates_count": measured,
                "warmup": warmup_config,
            },
        }
    if kind in {"open-loop", "request-rate"}:
        config = {
            "request_rate": trials["request_rate"],
            "arrival": trials.get("arrival", "poisson"),
            "max_in_flight_requests": concurrencies,
            "measured_candidates_count": measured,
            "warmup": warmup_config,
        }
        if "burstiness" in trials:
            config["burstiness"] = trials["burstiness"]
        return {"name": "load", "plugin": "request-rate", "config": config}
    if kind in {"historical", "historical-replay"}:
        return {
            "name": "load",
            "plugin": "historical-replay",
            "config": {
                "time_scale": trials.get("time_scale", 1.0),
                "max_in_flight_requests": concurrencies,
                "measured_candidates_count": measured,
                "warmup": warmup_config,
            },
        }
    if kind == "fixed-active-sessions":
        return {
            "name": "load",
            "plugin": "fixed-active-sessions",
            "config": {**{k: v for k, v in trials.items() if k != "kind"}, "warmup": warmup_config},
        }
    if kind == "session-request-rate":
        return {
            "name": "load",
            "plugin": "session-request-rate",
            "config": {**{k: v for k, v in trials.items() if k != "kind"}, "warmup": warmup_config},
        }
    raise ValueError(f"unsupported e2e workload kind: {kind!r}")


def _run_case(
    tmp_path: Path,
    *,
    name: str,
    base_url: str,
    model: str,
    protocol: str,
    endpoint: str,
    profile: str,
    source: Path,
    stream: bool,
    dataset_overrides: dict | None = None,
    selection: dict | None = None,
    trials: dict | None = None,
    warmup: dict | None = None,
    quality: dict | None = None,
    exporters: list[dict] | None = None,
    console: bool = False,
    expected_stdout: tuple[str, ...] = (),
    timeout_s: float = 300,
) -> Path:
    from perf_benchmark.datasets.preparation.profiles import dataset_plugin_id_for_profile

    result_db = tmp_path / f"{name}.db"
    overrides = dict(dataset_overrides or {})
    dataset_config = {
        "path": str(source),
        "work_dir": str(tmp_path / f"{name}-work"),
        "memory_budget_mb": 256,
        "prefetch_units": 64,
        "prefetch_mb": 64,
    }
    if "profile_settings" in overrides:
        dataset_config["settings"] = overrides.pop("profile_settings")
    dataset_config.update(overrides)

    trial_config = (
        dict(trials)
        if trials is not None
        else {
            "kind": "closed-loop",
            "concurrencies": 1,
            "measured_candidates_count": 1,
        }
    )
    activations = [
        {
            "name": "corpus",
            "plugin": dataset_plugin_id_for_profile(profile),
            "config": dataset_config,
        },
        {
            "name": "select",
            "plugin": "selection",
            "config": selection or {},
        },
        _workload_activation(trial_config, warmup),
        {
            "name": "api",
            "plugin": protocol,
            "config": {
                "base_url": base_url,
                "model": model,
                "endpoint": endpoint,
                "stream": stream,
                "timeout_s": 180,
                "extra_body": {"think": False},
            },
        },
    ]
    for index, exporter in enumerate(exporters or ()):
        kind = exporter["kind"]
        plugin = _EXPORTER_PLUGINS[kind]
        config = {key: value for key, value in exporter.items() if key != "kind"}
        activations.append({"name": kind, "plugin": plugin, "config": config})
    if console:
        activations.append({"name": "console", "plugin": "console-reporter", "config": {}})

    benchmark: dict = {
        "fact_store": {"database": str(result_db)},
    }
    if quality is not None:
        benchmark["quality"] = quality

    config = {"benchmark": benchmark, "activations": activations}
    config_path = tmp_path / f"{name}.yaml"
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    log_path = tmp_path / f"{name}.log"
    executable = Path(sys.executable).with_name("perf-benchmark")
    command = [
        str(executable),
        "run",
        "--config",
        str(config_path),
        "--log-file",
        str(log_path),
        "--log-max-bytes",
        "1048576",
        "--debug",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s)
    assert result.returncode == 0, result.stdout + result.stderr
    normalized_stdout = " ".join(result.stdout.split())
    for expected in expected_stdout:
        assert expected in normalized_stdout
    logs = log_path.read_text(encoding="utf-8")
    # Preflight is skipped when model is already configured; assert measured-run markers.
    for message in ("TrialStarted", "RequestCompleted"):
        assert message in logs
    return result_db


def _assert_success(
    result_db: Path,
    *,
    request_count: int = 1,
    completion_tokens: int | None = None,
) -> None:
    with sqlite3.connect(result_db) as connection:
        assert connection.execute("select status from runs").fetchall() == [("completed",)]
        assert connection.execute("select status from trials").fetchall() == [("completed",)]
        row = connection.execute(
            "select count(*), sum(outcome = 'success'), min(http_status), "
            "total(coalesce(completion_tokens, 0)) from request_results"
        ).fetchone()
        logical = connection.execute(
            "select count(*), sum(outcome = 'success'), sum(attempt_count), sum(retry_count) "
            "from logical_requests"
        ).fetchone()
    assert row[:3] == (request_count, request_count, 200)
    assert logical == (request_count, request_count, request_count, 0)
    if completion_tokens is not None:
        assert row[3] == completion_tokens



def _chat_signature(value: dict) -> str:
    body = {"messages": value["messages"]}
    for key in ("tools", "tool_choice"):
        if key in value and value[key] not in (None, [], {}):
            body[key] = value[key]
    encoded = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


@contextmanager
def _recording_chat_proxy(
    ollama_service,
    captured: list[dict],
    *,
    overload_after: int | None = None,
    settle_s: float = 0,
    overload_delay_s: float = 0,
    fail_first_requests: int = 0,
):
    capture_lock = threading.Lock()
    active_requests = 0

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self._send(200, "application/json", json.dumps(
                {"data": [{"id": CHAT_MODEL, "object": "model"}]}
            ).encode())

        def do_POST(self) -> None:
            nonlocal active_requests
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            record = {
                "signature": _chat_signature(payload),
                "started_ns": time.monotonic_ns(),
                "stream": payload.get("stream"),
                "max_tokens": payload.get("max_tokens"),
                "model": payload.get("model"),
                "temperature": payload.get("temperature"),
            }
            with capture_lock:
                active_requests += 1
                captured.append(record)
                fail_request = len(captured) <= fail_first_requests
            try:
                if fail_request:
                    status = 503
                    content_type = "application/json"
                    body = b'{"error":{"message":"transient e2e failure"}}'
                    record["overload_delayed"] = False
                elif settle_s:
                    time.sleep(settle_s)
                if not fail_request:
                    with capture_lock:
                        overload_delayed = (
                            overload_after is not None and active_requests > overload_after
                        )
                    record["overload_delayed"] = overload_delayed
                    if overload_delayed:
                        time.sleep(overload_delay_s)
                    request = urllib.request.Request(
                        f"{ollama_service.base_url}/v1/chat/completions",
                        data=json.dumps(payload, ensure_ascii=False).encode(),
                        headers={"Content-Type": "application/json"},
                    )
                    try:
                        with urllib.request.urlopen(request, timeout=300) as response:
                            status = response.status
                            content_type = response.headers.get(
                                "Content-Type", "application/json"
                            )
                            body = response.read()
                    except urllib.error.HTTPError as error:
                        status = error.code
                        content_type = error.headers.get("Content-Type", "application/json")
                        body = error.read()
                record["http_status"] = status
            finally:
                record["completed_ns"] = time.monotonic_ns()
                with capture_lock:
                    active_requests -= 1
            self._send(status, content_type, body)

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _max_overlapping(records: list[dict]) -> int:
    events = []
    for record in records:
        events.extend(((record["started_ns"], 1), (record["completed_ns"], -1)))
    active = high_water = 0
    for _timestamp, delta in sorted(events, key=lambda item: (item[0], item[1])):
        active += delta
        high_water = max(high_water, active)
    return high_water


@contextmanager
def _responses_proxy(ollama_service, captured: dict):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self._json(200, {"data": [{"id": CHAT_MODEL, "object": "model"}]})

        def do_POST(self) -> None:
            if self.path != "/v1/responses":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            captured["request"] = payload
            request = urllib.request.Request(
                f"{ollama_service.base_url}/v1/chat/completions",
                data=json.dumps(
                    {
                        "model": payload["model"],
                        "messages": payload["input"],
                        "stream": False,
                        "max_tokens": payload.get("max_output_tokens"),
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=180) as response:
                captured["ollama_status"] = response.status
                chat = json.load(response)
            usage = chat.get("usage") or {}
            self._json(
                200,
                {
                    "status": "completed",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {
                                    "type": "output_text",
                                    "text": chat["choices"][0]["message"]["content"],
                                }
                            ],
                        }
                    ],
                    "usage": {
                        "input_tokens": usage.get("prompt_tokens", 0),
                        "output_tokens": usage.get("completion_tokens", 0),
                    },
                },
            )

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_streaming_chat_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    row = _chat_row("chat-stream", "Reply OK.")
    source = _write_jsonl(tmp_path / "chat-stream.jsonl", [row])
    captured: list[dict] = []

    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="chat-stream",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=True,
        )

    assert len(captured) == 1
    assert captured[0]["signature"] == _chat_signature(row)
    assert captured[0]["stream"] is True
    assert captured[0]["http_status"] == 200
    with sqlite3.connect(result_db) as connection:
        started_ns, first_output_ns, completed_ns = connection.execute(
            "SELECT started_ns, first_output_ns, completed_ns FROM request_results"
        ).fetchone()
    assert started_ns <= first_output_ns <= completed_ns
    _assert_success(result_db)


def test_non_streaming_chat_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    row = _chat_row("chat-non-stream", "Reply OK.")
    source = _write_jsonl(tmp_path / "chat-non-stream.jsonl", [row])
    captured: list[dict] = []

    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="chat-non-stream",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=False,
        )

    assert len(captured) == 1
    assert captured[0]["signature"] == _chat_signature(row)
    assert captured[0]["stream"] is False
    assert captured[0]["http_status"] == 200
    _assert_success(result_db)


def test_configured_html_export_after_real_model_run(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "html-export.jsonl",
        [_chat_row("html-export", "Reply OK.")],
    )
    output = tmp_path / "report.html"
    with _recording_chat_proxy(ollama_service, []) as base_url:
        result_db = _run_case(
            tmp_path,
            name="configured-html-export",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=False,
            exporters=[{"kind": "html", "output": str(output)}],
        )

    assert output.is_file()
    assert "<!doctype html>" in output.read_text(encoding="utf-8").lower()
    post_process_db = result_db.parent / "result-projections" / "post-process.sqlite3"
    with sqlite3.connect(post_process_db) as connection:
        execution = connection.execute(
            "SELECT implementation_identity, status, config_json, artifact_identity "
            "FROM post_process_executions"
        ).fetchone()
    assert execution[:2] == ("html@1", "succeeded")
    exported = json.loads(execution[2])
    assert exported["output"] == str(output)
    assert exported["scope"]["kind"] == "run"
    assert execution[3] == hashlib.sha256(output.read_bytes()).hexdigest()
    _assert_success(result_db)


def test_streaming_completions_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "completions-stream.jsonl",
        [{"id": "completion-stream", "prompt": "Reply OK.", "max_tokens": 2}],
    )
    result_db = _run_case(
        tmp_path,
        name="completions-stream",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-completions",
        endpoint="/v1/completions",
        profile="openai-completions",
        source=source,
        stream=True,
    )

    with sqlite3.connect(result_db) as connection:
        first_output_ns, prompt_tokens, completion_tokens = connection.execute(
            "SELECT first_output_ns, prompt_tokens, completion_tokens FROM request_results"
        ).fetchone()
    assert first_output_ns is not None
    assert prompt_tokens > 0
    assert completion_tokens > 0
    _assert_success(result_db)


def test_non_streaming_responses_api_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "responses.jsonl",
        [_chat_row("responses-non-stream", "Reply OK.")],
    )
    captured: dict = {}
    with _responses_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="responses-non-stream",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-responses",
            endpoint="/v1/responses",
            profile="openai-messages",
            source=source,
            stream=False,
        )

    assert captured["ollama_status"] == 200
    assert captured["request"]["stream"] is False
    assert captured["request"]["input"] == [
        {"role": "user", "content": "Reply OK."}
    ]
    _assert_success(result_db)



def test_request_warmup_is_isolated_from_measured_facts_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    rows = [_chat_row(f"warmup-{index}", f"Reply {index}.") for index in range(3)]
    source = _write_jsonl(tmp_path / "warmup.jsonl", rows)
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="request-warmup",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=True,
            trials={
                "kind": "closed-loop",
                "concurrencies": 1,
                "measured_candidates_count": 2,
            },
            warmup={"kind": "request-count", "count": 1, "concurrency": 1},
        )

    with sqlite3.connect(result_db) as connection:
        attempts = connection.execute(
            "SELECT phase, source_request_id, outcome FROM request_results ORDER BY rowid"
        ).fetchall()
        selection = connection.execute(
            "SELECT warmup_rank_start, warmup_rank_count, "
            "measured_rank_start, measured_rank_count FROM trials"
        ).fetchone()
    assert attempts == [
        ("warmup", "warmup-0", "success"),
        ("steady", "warmup-1", "success"),
        ("steady", "warmup-2", "success"),
    ]
    assert len(attempts) == 3
    assert selection == (0, 1, 1, 2)
    assert len(captured) == 3


def test_open_loop_request_rate_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    rows = [_chat_row(f"rate-{index}", f"Reply {index}.") for index in range(4)]
    source = _write_jsonl(tmp_path / "request-rate.jsonl", rows)
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured, settle_s=0.1) as base_url:
        result_db = _run_case(
            tmp_path,
            name="request-rate-poisson",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=True,
            trials={
                "kind": "open-loop",
                "concurrencies": 3,
                "request_rate": 8,
                "arrival": "poisson",
                "measured_candidates_count": 4,
            },
        )

    with sqlite3.connect(result_db) as connection:
        workload_config = json.loads(
            connection.execute("SELECT workload_config_json FROM trials").fetchone()[0]
        )
        offered_ns = [
            row[0]
            for row in connection.execute(
                "SELECT offered_ns FROM logical_requests ORDER BY offered_ns"
            ).fetchall()
        ]
    assert workload_config["arrival"] == "poisson"
    assert workload_config["max_in_flight_requests"] == 3
    assert len(set(offered_ns)) == 4
    assert 1 < _max_overlapping(captured) <= 3
    _assert_success(result_db, request_count=4)






def test_historical_request_replay_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "historical-replay.jsonl",
        [
            _chat_row(
                f"history-{index}",
                f"Reply {index}.",
                created=f"2026-01-01T00:00:0{index}.000Z",
            )
            for index in range(3)
        ],
    )
    with _recording_chat_proxy(ollama_service, []) as base_url:
        result_db = _run_case(
            tmp_path,
            name="historical-replay",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="openai-messages",
            source=source,
            stream=True,
            trials={
                "kind": "historical",
                "concurrencies": 3,
                "time_scale": 2,
                "measured_candidates_count": 3,
            },
        )

    with sqlite3.connect(result_db) as connection:
        offered = connection.execute(
            "SELECT source_request_id, offered_ns FROM logical_requests ORDER BY offered_ns"
        ).fetchall()
        workload_config = json.loads(
            connection.execute("SELECT workload_config_json FROM trials").fetchone()[0]
        )
    assert [source_request_id for source_request_id, _ in offered] == [
        "history-0",
        "history-1",
        "history-2",
    ]
    gaps_ms = [
        (right[1] - left[1]) / 1e6 for left, right in zip(offered, offered[1:])
    ]
    assert all(350 <= gap_ms <= 750 for gap_ms in gaps_ms)
    assert workload_config == {
        "kind": "historical-replay",
        "time_scale": 2.0,
        "max_in_flight_requests": 3,
        "duration_s": None,
        "on_exhaustion": "cycle",
        "drain_timeout_s": 60.0,
    }
    _assert_success(result_db, request_count=3)


def test_production_trace_envelope_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    private_prompt = "private production prompt"
    source = _write_jsonl(
        tmp_path / "production-trace.jsonl",
        [
            {
                "request_id": "trace-request",
                "timestamp": "2026-01-01T00:00:00Z",
                "request_body": {
                    "model": CHAT_MODEL,
                    "messages": [{"role": "user", "content": private_prompt}],
                    "max_tokens": 1,
                },
            }
        ],
    )
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="production-trace",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            profile="production-trace",
            source=source,
            stream=True,
            dataset_overrides={
                "profile_settings": {"hmac_key": "e2e-trace-hmac-secret"},
            },
        )

    assert len(captured) == 1
    assert captured[0]["model"] == CHAT_MODEL
    with sqlite3.connect(result_db) as connection:
        source_request_id = connection.execute(
            "SELECT source_request_id FROM request_results"
        ).fetchone()[0]
        fact_tables = (
            "logical_requests",
            "request_results",
            "arrival_facts",
            "session_results",
            "metric_samples",
            "metric_points",
        )
        result_dump = repr(
            [connection.execute(f"SELECT * FROM {table}").fetchall() for table in fact_tables]
        )
    assert source_request_id == "trace-request"
    assert private_prompt not in result_dump
    assert "e2e-trace-hmac-secret" not in result_dump
    _assert_success(result_db)



def test_embedding_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(EMBEDDING_MODEL)
    source = _write_jsonl(tmp_path / "embedding.jsonl", [{"id": "e1", "input": ["hello"]}])
    result_db = _run_case(
        tmp_path,
        name="embedding",
        base_url=ollama_service.base_url,
        model=EMBEDDING_MODEL,
        protocol="openai-embeddings",
        endpoint="/v1/embeddings",
        profile="openai-embeddings",
        source=source,
        stream=False,
        quality={"steady": {"min_ratio": 0.5, "min_duration_s": 0.01}},
    )
    _assert_success(result_db, completion_tokens=0)


@contextmanager
def _rerank_proxy(ollama_service, captured: dict):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != "/v1/models":
                self.send_error(404)
                return
            self._json(200, {"data": [{"id": CHAT_MODEL, "object": "model"}]})

        def do_POST(self) -> None:
            if self.path != "/v1/rerank":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            captured["request"] = payload
            prompt = f"Query: {payload['query']}\nDocuments: {payload['documents']}\nReply OK."
            request = urllib.request.Request(
                f"{ollama_service.base_url}/v1/chat/completions",
                data=json.dumps(
                    {
                        "model": CHAT_MODEL,
                        "messages": [{"role": "user", "content": prompt}],
                        "stream": False,
                        "max_tokens": 1,
                    }
                ).encode(),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(request, timeout=180) as response:
                captured["ollama_status"] = response.status
                usage = json.load(response).get("usage", {})
            results = [
                {"index": index, "relevance_score": float(index == 0)}
                for index in range(len(payload["documents"]))
            ]
            self._json(200, {"results": results, "usage": usage})

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format: str, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_rerank_proxy_path_calls_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "rerank.jsonl",
        [{"id": "r1", "query": "best database", "documents": ["SQLite", "orange"]}],
    )
    captured: dict = {}
    with _rerank_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="rerank",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-rerank",
            endpoint="/v1/rerank",
            profile="openai-rerank",
            source=source,
            stream=False,
        )
    _assert_success(result_db, completion_tokens=0)
    assert captured["ollama_status"] == 200
    assert captured["request"]["documents"] == ["SQLite", "orange"]


def test_audio_transcription_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    assert AUDIO_FIXTURE.is_file()
    ollama_service.pull(AUDIO_MODEL)
    source = _write_jsonl(
        tmp_path / "audio.jsonl",
        [{"id": "a1", "audio_path": str(AUDIO_FIXTURE), "format": "wav"}],
    )
    result_db = _run_case(
        tmp_path,
        name="audio",
        base_url=ollama_service.base_url,
        model=AUDIO_MODEL,
        protocol="openai-audio",
        endpoint="/v1/audio/transcriptions",
        profile="openai-audio",
        source=source,
        stream=False,
    )
    _assert_success(result_db)
