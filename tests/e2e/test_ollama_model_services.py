from __future__ import annotations

import json
import hashlib
import os
import shutil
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
import toml

pytestmark = pytest.mark.e2e
CHAT_MODEL = os.getenv("PERF_OLLAMA_CHAT_MODEL", "qwen3.5:0.8b")
EMBEDDING_MODEL = os.getenv("PERF_OLLAMA_EMBEDDING_MODEL", "all-minilm")
AUDIO_MODEL = os.getenv("PERF_OLLAMA_AUDIO_MODEL", "gabegoodhart/granite4.1-speech:2b")
AUDIO_FIXTURE = Path(__file__).parents[1] / "fixtures/e2e/hello.wav"
PROJECT_ROOT = Path(__file__).parents[2]
EXTERNAL_DATA_ROOT = Path(__file__).parents[3]


def _write_jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )
    return path


def _run_case(
    tmp_path: Path,
    *,
    name: str,
    base_url: str,
    model: str,
    protocol: str,
    endpoint: str,
    adapter: str,
    source: Path,
    stream: bool,
    reader_kind: str = "jsonl",
    output_tokens: int | None = None,
    dataset_overrides: dict | None = None,
    workload: dict | None = None,
    selection: dict | None = None,
    trials: dict | None = None,
    warmup: dict | None = None,
    quality: dict | None = None,
    exporters: list[dict] | None = None,
    console: bool = False,
    expected_stdout: tuple[str, ...] = (),
    timeout_s: float = 300,
) -> Path:
    result_db = tmp_path / f"{name}.db"
    dataset = {
        "path": str(source),
        "reader": {"kind": reader_kind},
        "adapter": {"kind": adapter},
        "work_dir": str(tmp_path / f"{name}-work"),
        "memory_budget_mb": 64,
        "ingest_batch_rows": 8,
        "ingest_batch_bytes": 4 * 1024 * 1024,
        "prefetch_units": 2,
        "prefetch_mb": 4,
    }
    if output_tokens is not None:
        dataset["transforms"] = [
            {"kind": "fixed-output-tokens", "output_tokens": output_tokens}
        ]
    dataset.update(dataset_overrides or {})
    config = {
        "metadata": {"engine": f"ollama-{name}"},
        "target": {
            "base_url": base_url,
            "model": model,
            "protocol": {
                "kind": protocol,
                "endpoint": endpoint,
                "stream": stream,
                "timeout_s": 180,
            },
        },
        "dataset": dataset,
        "selection": selection or {},
        "workload": workload or {"kind": "fixed-concurrency", "concurrency": 1},
        "trials": trials or {"kind": "single"},
        "warmup": warmup or {"kind": "disabled"},
        "results": {
            "database": str(result_db),
            "reporters": [{"kind": "console"}] if console else [],
            "exporters": exporters or [],
        },
    }
    if quality is not None:
        config["quality"] = quality
    config_path = tmp_path / f"{name}.toml"
    config_path.write_text(toml.dumps(config), encoding="utf-8")
    log_path = tmp_path / f"{name}.log"
    executable = Path(sys.executable).with_name("perf-benchmark")
    command = [
        str(executable),
        "--log-file",
        str(log_path),
        "--log-max-bytes",
        "1048576",
        "--debug",
        "run",
        "--config",
        str(config_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s)
    assert result.returncode == 0, result.stdout + result.stderr
    normalized_stdout = " ".join(result.stdout.split())
    for expected in expected_stdout:
        assert expected in normalized_stdout
    logs = log_path.read_text(encoding="utf-8")
    for message in ("model_preflight_start", "dataset_prepare_start", "RequestCompleted"):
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
        counts = dict(
            connection.execute(
                "select metric, value from metric_points where statistic='value' "
                "and metric in ('offered','admitted','attempts','retries')"
            )
        )
    assert row[:3] == (request_count, request_count, 200)
    assert logical == (request_count, request_count, request_count, 0)
    assert counts == {
        "offered": request_count,
        "admitted": request_count,
        "attempts": request_count,
        "retries": 0,
    }
    if completion_tokens is not None:
        assert row[3] == completion_tokens


def _external_source(environment: str, default_name: str, *, directory: bool) -> Path:
    source = Path(os.getenv(environment, str(EXTERNAL_DATA_ROOT / default_name)))
    exists = source.is_dir() if directory else source.is_file()
    if not exists:
        pytest.skip(f"{environment} does not point to an existing dataset: {source}")
    return source


def _copy_jsonl_prefix(source: Path, destination: Path, count: int) -> list[dict]:
    rows = []
    with source.open("r", encoding="utf-8") as input_stream, destination.open(
        "w", encoding="utf-8"
    ) as output_stream:
        for line_number, line in enumerate(input_stream, start=1):
            if len(rows) == count:
                break
            row = json.loads(line)
            if not isinstance(row, dict):
                raise AssertionError(f"{source}:{line_number} is not a JSON object")
            rows.append(row)
            output_stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    assert len(rows) == count, f"{source} has fewer than {count} records"
    return rows


def _copy_swe_user_sample(source: Path, destination: Path) -> tuple[list[dict], dict]:
    destination.mkdir()
    first_by_user: dict[str, tuple[Path, int]] = {}
    pair: tuple[Path, Path] | None = None
    pair_user: str | None = None
    max_messages = int(os.getenv("PERF_E2E_SWE_MAX_MESSAGES", "16"))
    max_files = int(os.getenv("PERF_E2E_SWE_SCAN_FILES", "9600"))

    with os.scandir(source) as entries:
        for scanned, entry in enumerate(entries, start=1):
            if scanned > max_files:
                break
            if not entry.is_file() or not entry.name.endswith(".json"):
                continue
            with open(entry.path, "r", encoding="utf-8") as stream:
                row = json.load(stream)
            user = row.get("token_name")
            messages = row.get("messages")
            if not user or not isinstance(messages, list) or len(messages) > max_messages:
                continue
            path = Path(entry.path)
            previous = first_by_user.get(str(user))
            if previous is None:
                first_by_user[str(user)] = (path, int(row["created"]))
            elif pair is None:
                pair = (previous[0], path)
                pair_user = str(user)
            if pair is not None and any(user_key != pair_user for user_key in first_by_user):
                break

    if pair is None or pair_user is None:
        raise AssertionError(
            f"no repeated token_name with <= {max_messages} messages found in {source}"
        )
    other_path = next(
        path for user_key, (path, _created) in first_by_user.items() if user_key != pair_user
    )
    pair_items = []
    for path in pair:
        with path.open("r", encoding="utf-8") as stream:
            pair_items.append((json.load(stream), path))
    pair_items.sort(key=lambda item: (float(item[0]["created"]), str(item[0].get("id", ""))))
    pair_rows = [row for row, _path in pair_items]
    with other_path.open("r", encoding="utf-8") as stream:
        other_row = json.load(stream)

    selected_paths = [path for _row, path in pair_items] + [other_path]
    for index, path in enumerate(selected_paths):
        shutil.copyfile(path, destination / f"{index:04d}.json")
    return pair_rows, other_row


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
def _responses_adapter(ollama_service, captured: dict):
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
    row = {
        "id": "chat-stream",
        "messages": [{"role": "user", "content": "Reply OK."}],
    }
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
            adapter="openai-messages",
            source=source,
            stream=True,
            output_tokens=2,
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
    row = {
        "id": "chat-non-stream",
        "messages": [{"role": "user", "content": "Reply OK."}],
    }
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
            adapter="openai-messages",
            source=source,
            stream=False,
            output_tokens=2,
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
        [{"id": "html-export", "messages": [{"role": "user", "content": "Reply OK."}]}],
    )
    output = tmp_path / "report.html"
    result_db = _run_case(
        tmp_path,
        name="configured-html-export",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-chat",
        endpoint="/v1/chat/completions",
        adapter="openai-messages",
        source=source,
        stream=False,
        output_tokens=1,
        exporters=[{"kind": "html", "output": str(output)}],
    )

    assert output.is_file()
    assert "<!doctype html>" in output.read_text(encoding="utf-8").lower()
    with sqlite3.connect(result_db) as connection:
        execution = connection.execute(
            "SELECT plugin_name, status, artifact_path, artifact_hash "
            "FROM post_process_executions"
        ).fetchone()
    assert execution[:3] == ("html", "completed", str(output))
    assert execution[3] == hashlib.sha256(output.read_bytes()).hexdigest()
    _assert_success(result_db)


def test_streaming_completions_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "completions-stream.jsonl",
        [{"id": "completion-stream", "prompt": "Reply OK."}],
    )
    result_db = _run_case(
        tmp_path,
        name="completions-stream",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-completions",
        endpoint="/v1/completions",
        adapter="openai-completions",
        source=source,
        stream=True,
        output_tokens=2,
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
        [
            {
                "id": "responses-non-stream",
                "messages": [{"role": "user", "content": "Reply OK."}],
            }
        ],
    )
    captured: dict = {}
    with _responses_adapter(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="responses-non-stream",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-responses",
            endpoint="/v1/responses",
            adapter="openai-messages",
            source=source,
            stream=False,
            output_tokens=2,
        )

    assert captured["ollama_status"] == 200
    assert captured["request"]["stream"] is False
    assert captured["request"]["max_output_tokens"] == 2
    assert captured["request"]["input"] == [
        {"role": "user", "content": "Reply OK."}
    ]
    _assert_success(result_db)


def test_seeded_synthetic_text_generation_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = tmp_path / "synthetic-text.json"
    source.write_text(
        json.dumps(
            {
                "count": 4,
                "seed": 2024,
                "input_tokens": {"distribution": "uniform", "min": 4, "max": 8},
                "output_tokens": {"distribution": "constant", "value": 2},
                "shared_prefix_tokens": 2,
                "shared_prefix_count": 2,
            }
        ),
        encoding="utf-8",
    )
    result_db = _run_case(
        tmp_path,
        name="synthetic-text",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-chat",
        endpoint="/v1/chat/completions",
        adapter="openai-messages",
        source=source,
        stream=True,
        reader_kind="synthetic-token",
        dataset_overrides={
            "tokenizer": {
                "kind": "local",
                "path": str(PROJECT_ROOT / "repository/tokenizer/qwen3-5"),
            }
        },
        selection={"orderer": {"kind": "stable-random", "seed": 2024}},
    )

    with sqlite3.connect(result_db) as connection:
        token_rows = connection.execute(
            "SELECT prompt_tokens, completion_tokens FROM request_results "
            "ORDER BY source_request_id"
        ).fetchall()
        run_manifest = json.loads(
            connection.execute("SELECT manifest_json FROM runs").fetchone()[0]
        )
        dataset_manifest = run_manifest["dataset"]
        selection_manifest = json.loads(
            connection.execute("SELECT selection_manifest_json FROM trials").fetchone()[0]
        )
    assert len(token_rows) == 4
    assert all(prompt_tokens > 0 for prompt_tokens, _ in token_rows)
    assert all(completion_tokens == 2 for _, completion_tokens in token_rows)
    assert dataset_manifest["raw_count"] == dataset_manifest["unit_count"] == 4
    assert dataset_manifest["reader_name"] == "synthetic-token"
    assert run_manifest["effective_config"]["selection"]["orderer"] == {
        "kind": "stable-random",
        "seed": 2024,
    }
    assert selection_manifest["measured"]["count"] == 4
    _assert_success(result_db, request_count=4)


def test_request_warmup_is_isolated_from_measured_facts_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    rows = [
        {
            "id": f"warmup-{index}",
            "messages": [{"role": "user", "content": f"Reply {index}."}],
        }
        for index in range(3)
    ]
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
            adapter="openai-messages",
            source=source,
            stream=True,
            output_tokens=1,
            selection={"measured_count": 2, "measured_allocation": "disjoint"},
            warmup={"kind": "request-count", "count": 1, "concurrency": 1},
        )

    with sqlite3.connect(result_db) as connection:
        attempts = connection.execute(
            "SELECT phase, source_request_id, outcome FROM request_results ORDER BY rowid"
        ).fetchall()
        offered = connection.execute(
            "SELECT value FROM metric_points WHERE metric='offered' AND statistic='value'"
        ).fetchone()[0]
        selection = json.loads(
            connection.execute("SELECT selection_manifest_json FROM trials").fetchone()[0]
        )
    assert attempts == [
        ("warmup", "warmup-0", "success"),
        ("steady", "warmup-1", "success"),
        ("steady", "warmup-2", "success"),
    ]
    assert offered == 2
    assert selection["warmup"]["rank_start"] == 0
    assert selection["warmup"]["count"] == 1
    assert selection["measured"]["rank_start"] == 1
    assert selection["measured"]["count"] == 2
    assert len(captured) == 3


def test_poisson_request_rate_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    rows = [
        {
            "id": f"rate-{index}",
            "messages": [{"role": "user", "content": f"Reply {index}."}],
        }
        for index in range(4)
    ]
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
            adapter="openai-messages",
            source=source,
            stream=True,
            output_tokens=1,
            workload={
                "kind": "request-rate",
                "request_rate": 8,
                "arrival": "poisson",
                "seed": 2024,
                "max_in_flight_requests": 3,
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
    assert workload_config["seed"] == 2024
    assert workload_config["max_in_flight_requests"] == 3
    assert len(set(offered_ns)) == 4
    assert 1 < _max_overlapping(captured) <= 3
    _assert_success(result_db, request_count=4)


def test_gamma_request_rate_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "request-rate-gamma.jsonl",
        [
            {
                "id": f"gamma-{index}",
                "messages": [{"role": "user", "content": f"Reply {index}."}],
            }
            for index in range(4)
        ],
    )
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured, settle_s=0.1) as base_url:
        result_db = _run_case(
            tmp_path,
            name="request-rate-gamma",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="openai-messages",
            source=source,
            stream=True,
            output_tokens=1,
            workload={
                "kind": "request-rate",
                "request_rate": 20,
                "arrival": "gamma",
                "burstiness": 2,
                "seed": 2024,
                "max_in_flight_requests": 3,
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
    assert workload_config["arrival"] == "gamma"
    assert workload_config["burstiness"] == 2
    assert workload_config["seed"] == 2024
    assert len(set(offered_ns)) == 4
    assert 1 < _max_overlapping(captured) <= 3
    _assert_success(result_db, request_count=4)


def test_session_request_rate_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "session-request-rate.jsonl",
        [
            {
                "id": f"session-{index}",
                "conversations": [
                    {"from": "human", "value": f"Question {index}.1"},
                    {"from": "assistant", "value": f"Answer {index}.1"},
                    {"from": "human", "value": f"Question {index}.2"},
                    {"from": "assistant", "value": f"Answer {index}.2"},
                ],
            }
            for index in range(2)
        ],
    )
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="session-request-rate",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="sharegpt-multi",
            source=source,
            stream=True,
            output_tokens=1,
            workload={
                "kind": "session-request-rate",
                "request_rate": 8,
                "arrival": "deterministic",
                "seed": 2024,
                "max_active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "session_admission": {
                    "kind": "fixed-session-arrival-rate",
                    "session_rate": 8,
                    "arrival": "deterministic",
                    "seed": 2024,
                },
                "ready_dispatch": "random",
                "context": {"kind": "recorded"},
            },
        )

    with sqlite3.connect(result_db) as connection:
        sessions = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results "
            "ORDER BY source_unit_id"
        ).fetchall()
        per_session = connection.execute(
            "SELECT session_id, started_ns, completed_ns FROM request_results "
            "ORDER BY session_id, started_ns"
        ).fetchall()
        workload_config = json.loads(
            connection.execute("SELECT workload_config_json FROM trials").fetchone()[0]
        )
    assert sessions == [("success", 2, 2), ("success", 2, 2)]
    assert workload_config["ready_dispatch"] == "random"
    assert workload_config["session_admission"]["kind"] == "fixed-session-arrival-rate"
    by_session: dict[str, list[tuple[int, int]]] = {}
    for session_id, started_ns, completed_ns in per_session:
        by_session.setdefault(session_id, []).append((started_ns, completed_ns))
    assert len(by_session) == 2
    assert all(turns[1][0] >= turns[0][1] for turns in by_session.values())
    assert _max_overlapping(captured) == 2
    _assert_success(result_db, request_count=4)


def test_fixed_active_sessions_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "fixed-active-sessions.jsonl",
        [
            {
                "id": f"fixed-session-{index}",
                "conversations": [
                    {"from": "human", "value": f"Question {index}.1"},
                    {"from": "assistant", "value": f"Answer {index}.1"},
                    {"from": "human", "value": f"Question {index}.2"},
                    {"from": "assistant", "value": f"Answer {index}.2"},
                ],
            }
            for index in range(2)
        ],
    )
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured, settle_s=0.1) as base_url:
        result_db = _run_case(
            tmp_path,
            name="fixed-active-sessions",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="sharegpt-multi",
            source=source,
            stream=True,
            output_tokens=1,
            workload={
                "kind": "fixed-active-sessions",
                "active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "context": {"kind": "recorded"},
            },
        )

    with sqlite3.connect(result_db) as connection:
        sessions = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results "
            "ORDER BY source_unit_id"
        ).fetchall()
        requests = connection.execute(
            "SELECT session_id, started_ns, completed_ns FROM request_results "
            "ORDER BY session_id, started_ns"
        ).fetchall()
    by_session: dict[str, list[tuple[int, int]]] = {}
    for session_id, started_ns, completed_ns in requests:
        by_session.setdefault(session_id, []).append((started_ns, completed_ns))
    assert sessions == [("success", 2, 2), ("success", 2, 2)]
    assert len(by_session) == 2
    assert all(turns[1][0] >= turns[0][1] for turns in by_session.values())
    assert _max_overlapping(captured) == 2
    _assert_success(result_db, request_count=4)


def test_session_retry_recovers_one_transient_http_failure_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "session-retry.jsonl",
        [
            {
                "id": "retry-session",
                "conversations": [
                    {"from": "human", "value": "Reply OK."},
                    {"from": "assistant", "value": "OK"},
                ],
            }
        ],
    )
    captured: list[dict] = []
    with _recording_chat_proxy(
        ollama_service, captured, fail_first_requests=1
    ) as base_url:
        result_db = _run_case(
            tmp_path,
            name="session-retry",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="sharegpt-multi",
            source=source,
            stream=True,
            output_tokens=1,
            workload={
                "kind": "fixed-active-sessions",
                "active_sessions": 1,
                "max_in_flight_requests": 1,
                "think_time": {"kind": "zero"},
                "context": {"kind": "recorded"},
                "error_policy": "retry-turn",
                "max_turn_retries": 1,
            },
        )

    with sqlite3.connect(result_db) as connection:
        logical = connection.execute(
            "SELECT outcome, attempt_count, retry_count FROM logical_requests"
        ).fetchone()
        attempts = connection.execute(
            "SELECT outcome, http_status FROM request_results ORDER BY rowid"
        ).fetchall()
        metrics = dict(
            connection.execute(
                "SELECT metric, value FROM metric_points WHERE statistic='value' "
                "AND metric IN ('offered','admitted','attempts','retries')"
            )
        )
        session = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results"
        ).fetchone()
    assert logical == ("success", 2, 1)
    assert attempts == [("http_error", 503), ("success", 200)]
    assert metrics == {"offered": 1, "admitted": 1, "attempts": 2, "retries": 1}
    assert session == ("success", 1, 1)
    assert [record["http_status"] for record in captured] == [503, 200]
    assert captured[0]["signature"] == captured[1]["signature"]


def test_historical_request_replay_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "historical-replay.jsonl",
        [
            {
                "id": f"history-{index}",
                "created_at": f"2026-01-01T00:00:0{index}.000Z",
                "messages": [{"role": "user", "content": f"Reply {index}."}],
            }
            for index in range(3)
        ],
    )
    result_db = _run_case(
        tmp_path,
        name="historical-replay",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-chat",
        endpoint="/v1/chat/completions",
        adapter="openai-messages",
        source=source,
        stream=True,
        output_tokens=1,
        selection={"orderer": {"kind": "historical-start-time"}},
        workload={
            "kind": "historical-replay",
            "time_scale": 2,
            "max_in_flight_requests": 3,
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
                    "temperature": 0,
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
            adapter="production-trace",
            source=source,
            stream=True,
            reader_kind="production-trace",
            dataset_overrides={
                "trace_body_allowlist": ["temperature"],
                "trace_hmac_key": "e2e-trace-hmac-secret",
            },
        )

    assert len(captured) == 1
    assert captured[0]["model"] == CHAT_MODEL
    assert captured[0]["temperature"] == 0
    with sqlite3.connect(result_db) as connection:
        source_request_id = connection.execute(
            "SELECT source_request_id FROM request_results"
        ).fetchone()[0]
        result_dump = "\n".join(connection.iterdump())
    assert source_request_id == "trace-request"
    assert private_prompt not in result_dump
    assert "e2e-trace-hmac-secret" not in result_dump
    _assert_success(result_db)


def test_multimodal_service_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = tmp_path / "image-manifest.json"
    source.write_text(
        json.dumps(
            {
                "kind": "image",
                "count": 1,
                "seed": 2024,
                "asset_dir": str(tmp_path / "images"),
                "image": {"width": 16, "height": 16},
            }
        ),
        encoding="utf-8",
    )
    result_db = _run_case(
        tmp_path,
        name="multimodal",
        base_url=ollama_service.base_url,
        model=CHAT_MODEL,
        protocol="openai-multimodal",
        endpoint="/v1/chat/completions",
        adapter="openai-messages",
        source=source,
        stream=True,
        reader_kind="synthetic-token",
        output_tokens=8,
    )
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
        adapter="openai-embeddings",
        source=source,
        stream=False,
        quality={"steady": {"min_occupancy_ratio": 0.5, "min_duration_s": 0.01}},
    )
    _assert_success(result_db, completion_tokens=0)


@contextmanager
def _rerank_adapter(ollama_service, captured: dict):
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


def test_rerank_adapter_path_calls_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    ollama_service.pull(CHAT_MODEL)
    source = _write_jsonl(
        tmp_path / "rerank.jsonl",
        [{"id": "r1", "query": "best database", "documents": ["SQLite", "orange"]}],
    )
    captured: dict = {}
    with _rerank_adapter(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="rerank",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-rerank",
            endpoint="/v1/rerank",
            adapter="openai-rerank",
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
        adapter="openai-audio",
        source=source,
        stream=False,
    )
    _assert_success(result_db)


def test_swe_bench_per_user_replay_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    source = _external_source(
        "PERF_E2E_SWE_DATASET", "swe_bench_openai_new_matched_v6", directory=True
    )
    pair_rows, other_row = _copy_swe_user_sample(source, tmp_path / "swe-sample")
    expected_rows = pair_rows + [other_row]
    expected_signatures = {_chat_signature(row) for row in expected_rows}
    assert len(expected_signatures) == 3
    assert pair_rows[0]["token_name"] == pair_rows[1]["token_name"]
    assert float(pair_rows[0]["created"]) <= float(pair_rows[1]["created"])

    ollama_service.pull(CHAT_MODEL)
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="swe-per-user",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="openai-messages",
            source=tmp_path / "swe-sample",
            stream=True,
            reader_kind="directory",
            output_tokens=1,
            dataset_overrides={
                "builder": {"kind": "conversation-trace"},
                "allow_user_key_fallback": True,
            },
            selection={"orderer": {"kind": "historical-start-time"}},
            workload={
                "kind": "fixed-active-sessions",
                "active_sessions": 2,
                "max_in_flight_requests": 2,
                "think_time": {"kind": "zero"},
                "context": {"kind": "recorded"},
                "drain_timeout_s": 300,
            },
            timeout_s=900,
        )

    assert len(captured) == 3
    assert {record["signature"] for record in captured} == expected_signatures
    assert all(
        (record["stream"], record["max_tokens"], record["http_status"])
        == (True, 1, 200)
        for record in captured
    )
    by_signature = {record["signature"]: record for record in captured}
    first = by_signature[_chat_signature(pair_rows[0])]
    second = by_signature[_chat_signature(pair_rows[1])]
    other = by_signature[_chat_signature(other_row)]
    assert second["started_ns"] >= first["completed_ns"]
    assert other["started_ns"] < max(first["completed_ns"], second["completed_ns"])

    expected_ids = {str(row["id"]) for row in expected_rows}
    pair_ids = [str(row["id"]) for row in pair_rows]
    with sqlite3.connect(result_db) as connection:
        run_statuses = connection.execute("SELECT status FROM runs").fetchall()
        trial = connection.execute(
            "SELECT status, workload_kind, workload_config_json, selection_manifest_json "
            "FROM trials"
        ).fetchone()
        requests = connection.execute(
            "SELECT source_request_id, session_id, outcome, http_status, started_ns, "
            "completed_ns, prompt_tokens, completion_tokens FROM request_results"
        ).fetchall()
        sessions = connection.execute(
            "SELECT outcome, turns_started, turns_completed FROM session_results"
        ).fetchall()
        pair_requests = connection.execute(
            "SELECT source_request_id, started_ns, completed_ns FROM request_results "
            "WHERE source_request_id IN (?, ?) ORDER BY started_ns",
            pair_ids,
        ).fetchall()
    workload_config = json.loads(trial[2])
    selection = json.loads(trial[3])
    assert run_statuses == [("completed",)]
    assert trial[:2] == ("completed", "fixed-active-sessions")
    assert (workload_config["active_sessions"], workload_config["think_time"]["kind"]) == (
        2,
        "zero",
    )
    assert (selection["measured"]["rank_start"], selection["measured"]["count"]) == (0, 2)
    assert {row[0] for row in requests} == expected_ids
    assert all(row[2:4] == ("success", 200) for row in requests)
    assert all(row[6] is not None and row[7] is not None for row in requests)
    assert len(sessions) == 2
    assert all(row[0] == "success" for row in sessions)
    assert sum(row[1] for row in sessions) == sum(row[2] for row in sessions) == 3
    assert [row[0] for row in pair_requests] == pair_ids
    assert pair_requests[1][1] >= pair_requests[0][2]


def test_length_pair_sweep_filters_inputs_and_overrides_outputs_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    rows = [
        {
            "id": f"length-{input_tokens}-{index}",
            "messages": [{"role": "user", "content": f"Reply {input_tokens}-{index}."}],
            "max_tokens": 9,
            "usage": {"prompt_tokens": input_tokens, "completion_tokens": 9},
        }
        for input_tokens in (8, 16)
        for index in range(2)
    ]
    source = _write_jsonl(tmp_path / "length-pair-sweep.jsonl", rows)
    expected_by_length = {
        input_tokens: {
            _chat_signature(row)
            for row in rows
            if row["usage"]["prompt_tokens"] == input_tokens
        }
        for input_tokens in (8, 16)
    }

    ollama_service.pull(CHAT_MODEL)
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured, settle_s=0.1) as base_url:
        result_db = _run_case(
            tmp_path,
            name="length-pair-sweep",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="openai-messages",
            source=source,
            stream=True,
            selection={"measured_count": 2, "measured_allocation": "reuse"},
            workload={"kind": "fixed-concurrency", "concurrency": 1},
            trials={
                "kind": "sweep",
                "concurrencies": [1],
                "length_pairs": [[8, 1], [16, 2]],
                "repetitions": 1,
                "min_valid_repetitions": 1,
            },
            quality={"steady": {"min_occupancy_ratio": 0.5, "min_duration_s": 0.01}},
        )

    assert len(captured) == 4
    assert {record["signature"] for record in captured[:2]} == expected_by_length[8]
    assert {record["signature"] for record in captured[2:]} == expected_by_length[16]
    assert [record["max_tokens"] for record in captured] == [1, 1, 2, 2]
    with sqlite3.connect(result_db) as connection:
        trials = connection.execute(
            "SELECT status, selection_manifest_json FROM trials ORDER BY trial_id"
        ).fetchall()
        attempts = connection.execute(
            "SELECT trial_id, source_request_id, completion_tokens FROM request_results "
            "ORDER BY trial_id, source_request_id"
        ).fetchall()
    assert [status for status, _manifest in trials] == ["completed", "completed"]
    assert [json.loads(manifest)["measured"]["count"] for _status, manifest in trials] == [2, 2]
    assert [row[2] for row in attempts] == [1, 1, 2, 2]


def test_openqa_variable_concurrency_sweep_with_disposable_ollama(
    tmp_path: Path, ollama_service
) -> None:
    source = _external_source("PERF_E2E_OPENQA_DATASET", "open_qa.jsonl", directory=False)
    rows = _copy_jsonl_prefix(source, tmp_path / "openqa-sample.jsonl", 6)
    expected_signatures = [
        _chat_signature({"messages": [{"role": "user", "content": row["question"]}]})
        for row in rows
    ]
    assert len(set(expected_signatures)) == 6

    ollama_service.pull(CHAT_MODEL)
    captured: list[dict] = []
    with _recording_chat_proxy(ollama_service, captured) as base_url:
        result_db = _run_case(
            tmp_path,
            name="openqa-sweep",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="openqa",
            source=tmp_path / "openqa-sample.jsonl",
            stream=True,
            output_tokens=2,
            dataset_overrides={"builder": {"kind": "independent-request"}},
            selection={
                "measured_count_multiplier": 2,
                "measured_allocation": "disjoint",
                "selectors": [{"kind": "first", "limit": 6}],
            },
            workload={"kind": "fixed-concurrency", "concurrency": 1},
            trials={
                "kind": "sweep",
                "concurrencies": [1, 2],
            },
            timeout_s=600,
        )

    expected_repetitions = (
        (1, 0, 2),
        (1, 0, 2),
        (1, 0, 2),
        (2, 2, 4),
        (2, 2, 4),
        (2, 2, 4),
    )
    assert len(captured) == 18
    assert all(
        (record["stream"], record["max_tokens"], record["http_status"])
        == (True, 2, 200)
        for record in captured
    )
    capture_offset = 0
    for concurrency, rank_start, rank_count in expected_repetitions:
        repetition_records = captured[capture_offset : capture_offset + rank_count]
        capture_offset += rank_count
        assert {record["signature"] for record in repetition_records} == set(
            expected_signatures[rank_start : rank_start + rank_count]
        )
        assert _max_overlapping(repetition_records) == concurrency

    with sqlite3.connect(result_db) as connection:
        run_statuses = connection.execute("SELECT status FROM runs").fetchall()
        trials = connection.execute(
            "SELECT trial_id, status, workload_config_json, selection_manifest_json "
            "FROM trials ORDER BY trial_id"
        ).fetchall()
        request_counts = connection.execute(
            "SELECT trial_id, COUNT(*), SUM(outcome = 'success'), MIN(http_status), "
            "COUNT(prompt_tokens), COUNT(completion_tokens) FROM request_results "
            "GROUP BY trial_id ORDER BY trial_id"
        ).fetchall()
        repetition_facts = connection.execute(
            "SELECT scope_id, metric, value FROM metric_points "
            "WHERE scope='sweep-point' AND metric LIKE 'repetition_%' "
            "ORDER BY scope_id, metric"
        ).fetchall()
    configs = [json.loads(row[2]) for row in trials]
    selections = [json.loads(row[3]) for row in trials]
    assert run_statuses == [("completed",)]
    assert [row[1] for row in trials] == ["completed"] * 6
    assert [config["concurrency"] for config in configs] == [1, 1, 1, 2, 2, 2]
    assert [
        (item["measured"]["rank_start"], item["measured"]["count"])
        for item in selections
    ] == [
        (0, 2),
        (0, 2),
        (0, 2),
        (2, 4),
        (2, 4),
        (2, 4),
    ]
    assert [row[1:] for row in request_counts] == [
        (2, 2, 200, 2, 2),
        (2, 2, 200, 2, 2),
        (2, 2, 200, 2, 2),
        (4, 4, 200, 4, 4),
        (4, 4, 200, 4, 4),
        (4, 4, 200, 4, 4),
    ]
    assert len(repetition_facts) == 8
    assert {
        metric: value
        for _scope_id, metric, value in repetition_facts
        if metric != "repetition_failed"
    } == {
        "repetition_expected": 3,
        "repetition_qualified": 1,
        "repetition_valid": 3,
    }
    assert all(
        value == 0
        for _scope_id, metric, value in repetition_facts
        if metric == "repetition_failed"
    )


def test_openqa_adaptive_sweep_finds_acc_with_disjoint_double_concurrency_data(
    tmp_path: Path, ollama_service
) -> None:
    source = _external_source("PERF_E2E_OPENQA_DATASET", "open_qa.jsonl", directory=False)
    rows = _copy_jsonl_prefix(source, tmp_path / "openqa-auto-tune.jsonl", 20)
    expected_signatures = [
        _chat_signature({"messages": [{"role": "user", "content": row["question"]}]})
        for row in rows
    ]
    assert len(set(expected_signatures)) == 20

    ollama_service.pull(CHAT_MODEL)
    captured: list[dict] = []
    with _recording_chat_proxy(
        ollama_service,
        captured,
        overload_after=2,
        settle_s=0.25,
        overload_delay_s=12,
    ) as base_url:
        result_db = _run_case(
            tmp_path,
            name="openqa-auto-tune",
            base_url=base_url,
            model=CHAT_MODEL,
            protocol="openai-chat",
            endpoint="/v1/chat/completions",
            adapter="openqa",
            source=tmp_path / "openqa-auto-tune.jsonl",
            stream=True,
            output_tokens=1,
            dataset_overrides={"builder": {"kind": "independent-request"}},
            selection={
                "measured_count_multiplier": 2,
                "measured_allocation": "disjoint",
                "selectors": [{"kind": "first", "limit": 20}],
            },
            workload={"kind": "fixed-concurrency", "concurrency": 1},
            trials={
                "kind": "sweep",
                "mode": "adaptive",
                "concurrencies": [1, 4],
                "repetitions": 1,
                "min_valid_repetitions": 1,
                "search_method": "binary",
                "concurrency_tolerance": 1,
                "threshold_tolerance_pct": 0,
            },
            quality={
                "capacity": [
                    {"metric": "ttft_mean", "operator": "<=", "threshold": 8000}
                ],
                "steady": {"min_occupancy_ratio": 0.5, "min_duration_s": 0.01},
            },
            console=True,
            expected_stdout=(
                "Maximum acceptable concurrency: 2",
                "tested: 1=pass, 2=pass, 3=fail, 4=fail",
            ),
            timeout_s=900,
        )

    expected_trials = (
        (1, 0, 2, True),
        (4, 2, 8, False),
        (2, 10, 4, True),
        (3, 14, 6, False),
    )
    assert len(captured) == 20
    assert len({record["signature"] for record in captured}) == 20
    assert {record["signature"] for record in captured} == set(expected_signatures)

    capture_offset = 0
    for concurrency, rank_start, rank_count, _passed in expected_trials:
        trial_records = captured[capture_offset : capture_offset + rank_count]
        capture_offset += rank_count
        assert rank_count == concurrency * 2
        assert {record["signature"] for record in trial_records} == set(
            expected_signatures[rank_start : rank_start + rank_count]
        )
        assert _max_overlapping(trial_records) == concurrency
        assert all(record["http_status"] == 200 for record in trial_records)
        assert any(record["overload_delayed"] for record in trial_records) is (not _passed)

    with sqlite3.connect(result_db) as connection:
        run_statuses = connection.execute("SELECT status FROM runs").fetchall()
        trials = connection.execute(
            "SELECT trial_id, status, workload_config_json, selection_manifest_json "
            "FROM trials ORDER BY trial_id"
        ).fetchall()
        request_counts = dict(
            connection.execute(
                "SELECT trial_id, COUNT(*) FROM request_results GROUP BY trial_id"
            ).fetchall()
        )
        capacity_points = dict(
            connection.execute(
                "SELECT trial_id, value FROM metric_points "
                "WHERE metric='capacity' AND statistic='passed'"
            ).fetchall()
        )
        ttft_means = dict(
            connection.execute(
                "SELECT trial_id, value FROM metric_points "
                "WHERE metric='ttft' AND statistic='mean'"
            ).fetchall()
        )
        source_request_ids = [
            row[0]
            for row in connection.execute(
                "SELECT source_request_id FROM request_results ORDER BY trial_id, started_ns"
            ).fetchall()
        ]

    observed = []
    for trial, expected in zip(trials, expected_trials):
        concurrency, rank_start, rank_count, passed = expected
        workload = json.loads(trial[2])
        selection = json.loads(trial[3])
        observed.append((concurrency, bool(capacity_points[trial[0]])))
        assert trial[1] == "completed"
        assert workload["concurrency"] == concurrency
        assert (selection["measured"]["rank_start"], selection["measured"]["count"]) == (
            rank_start,
            rank_count,
        )
        assert request_counts[trial[0]] == concurrency * 2
        assert bool(capacity_points[trial[0]]) is passed
        assert (ttft_means[trial[0]] <= 8000) is passed

    assert run_statuses == [("completed",)]
    assert len(source_request_ids) == len(set(source_request_ids)) == 20
    assert observed == [(1, True), (4, False), (2, True), (3, False)]
    assert max(concurrency for concurrency, passed in observed if passed) == 2
