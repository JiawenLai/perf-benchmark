import asyncio
import json

import aiohttp
import pytest

from perf_benchmark.plugins.saver.sqlite import SQLiteSaver, parse_settings
from perf_benchmark.plugins.saver.sqlite.body_store_index import BodyIndex
from perf_benchmark.plugins.saver.sqlite.body_store_mirror import decode_mirror


def settings(tmp_path, **options):
    return parse_settings({"path": "run.sqlite", "body_store": {
        "enabled": True, "path": str(tmp_path), **options,
    }})


def mirror(**options):
    return dict({"run_id": "run", "source_request_id": "gateway-id", "trial_id": "trial",
                 "turn_id": "turn", "attempt_no": 1, "text": "第一行\nsecond line", "complete": True}, **options)


def verdict(task, status="pass"):
    return {"id": task["id"], "lease": task["lease"], "status": status,
            "has_issue": False, "confidence": .8 if status == "review" else 1.0,
            "threshold": .8, "modelid": "judge", "reason": None, "config_id": "cfg",
            "inspector_version": "1", "inspected_at": "2026-11-20T03:00:00Z",
            "delete_after_inspection": True}


def test_stream_mirror_checks_finish_and_user_visible_text():
    def event(delta, finish=None):
        return "data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\r\n\r\n"
    sse = event({"reasoning_content": "private"}) + event({"content": "hello"}) + event({}, "stop") + "data: [DONE]\r\n\r\n"
    raw = mirror(protocol="openai-chat-sse", sse=sse)
    del raw["text"]
    visible = decode_mirror(raw, "run")
    assert visible["text"] == "hello" and visible["complete"]
    assert not decode_mirror(dict(raw, sse=sse.removesuffix("\r\n")), "run")["complete"]
    assert decode_mirror(dict(raw, sse=sse.split("data: [DONE]")[0]), "run")["reason"] == "interrupted"
    assert decode_mirror(dict(raw, sse=sse.replace('"stop"', '"length"')), "run")["reason"] == "truncated"
    tool = event({"tool_calls": [{"index": 0}]}, "tool_calls") + "data: [DONE]\n\n"
    assert decode_mirror(dict(raw, sse=tool), "run")["reason"] == "tool_call"


def test_durable_recovery_and_capacity(tmp_path):
    config = settings(tmp_path, max_files=1, review_max_bytes=1)["body_store"]
    store = BodyIndex(tmp_path / "run", "run", config)
    item = decode_mirror(mirror(), "run")
    accepted = store.accept(item)
    assert store.accept(item)["status"] == "duplicate"
    assert store.accept(dict(item, text="other"))["status"] == "conflict"
    assert store.accept(dict(item, attempt_no=2))["status"] == "capacity"
    task = store.claim(60)
    store.stage(verdict(task, "review"))
    assert store.verdicts(2)[0]["id"] == accepted["id"]
    store.close()

    store = BodyIndex(tmp_path / "run", "run", config)
    try:
        assert store.claim(60) is None
        assert store.verdicts(2)[0]["status"] == "review"
        store.acknowledge([task["id"]])
        assert store.diagnostics()["review_pending"] == 1
        assert list((tmp_path / "run" / "bodies").glob("*.txt"))[0].read_text() == task["text"]
        store.acknowledge([task["id"]])
        assert store.pending() == 0
    finally:
        store.close()


@pytest.mark.asyncio
async def test_separate_gateway_process_lease_and_commit(tmp_path):
    saver = SQLiteSaver(settings(tmp_path))
    handle = await saver.open_body_store("run", tmp_path)
    try:
        async with aiohttp.ClientSession() as client:
            async def post(url, data):
                async with client.post(url, json=data) as response:
                    return response.status, await response.json()
            assert (await post(handle.gateway_endpoint, mirror()))[1]["status"] == "saved"
            assert (await post(handle.gateway_endpoint, mirror()))[1]["status"] == "duplicate"
            _, expired = await post(handle.endpoint + "/claim", {"lease_seconds": 1})
            assert expired["text"] == mirror()["text"]
            await asyncio.sleep(1.05)
            _, current = await post(handle.endpoint + "/claim", {})
            assert expired["lease"] != current["lease"]
            assert (await post(handle.endpoint + "/verdict", verdict(expired)))[0] == 409
            assert (await post(handle.endpoint + "/verdict", verdict(current)))[0] == 200
            assert (await handle.verdicts(10))[0]["source_request_id"] == "gateway-id"
            body = next((tmp_path / "run" / ".spool" / "bodies").glob("*.txt"))
            assert body.read_text() == current["text"]
            await handle.acknowledge([current["id"]])
            assert not body.exists()
            assert await handle.pending() == 0
            await handle.stop_intake()
            assert (await post(handle.gateway_endpoint, mirror(attempt_no=2)))[0] == 409
    finally:
        await handle.close()
    assert not (tmp_path / "run" / "gateway.json").exists()


def test_delete_releases_slots_under_sustained_ack_and_index_is_bounded(tmp_path):
    config = settings(tmp_path, max_bytes=512 << 10, max_files=1)["body_store"]
    store = BodyIndex(tmp_path / "run", "run", config)
    try:
        oldest_id = None
        for number in range(1, 1001):
            item = decode_mirror(mirror(attempt_no=number), "run")
            record = store.accept(item)
            assert record["status"] == "saved"
            oldest_id = oldest_id or record["id"]
            task = store.claim(10)
            store.stage(verdict(task))
            store.acknowledge([task["id"]])
        metrics = store.diagnostics()
        assert metrics["peak_pending"] == 1 and metrics["peak_body_allocated_bytes"] >= len(mirror()["text"].encode())
        assert metrics["retired_tombstones"] > 500
        assert metrics["saved"] == metrics["deleted"] == 1000
        assert not list((tmp_path / "run" / "bodies").iterdir())
        assert store.accept(item)["status"] == "duplicate"
        replay = store.accept(decode_mirror(mirror(), "run"))
        assert replay["status"] == "saved" and replay["id"] == oldest_id
        assert sum(p.stat().st_blocks * 512 for p in (tmp_path / "run").rglob("*")) < config["max_bytes"]
    finally:
        store.close()


def test_reconcile_after_rename_or_unlink_before_state_commit(tmp_path):
    config = settings(tmp_path)["body_store"]
    folder = tmp_path / "run"
    index = BodyIndex(folder, "run", config)
    ident = index.accept(decode_mirror(mirror(), "run"))["id"]
    task = index.claim(20)
    index.stage(verdict(task, "review"))
    moved = folder / "review" / f"{ident}.txt"
    assert moved.exists()
    # Simulate process death between durable rename and index update.
    with index.db:
        index.db.execute("UPDATE samples SET state='cleanup',place='bodies' WHERE id=?", (ident,))
    index.close()
    index = BodyIndex(folder, "run", config)
    try:
        assert index.diagnostics()["review"] == 1
        assert moved.read_bytes().decode() == task["text"]
        ident = index.accept(decode_mirror(mirror(attempt_no=2), "run"))["id"]
        task = index.claim(20)
        index.stage(verdict(task))
        with index.db:
            index.db.execute("UPDATE samples SET state='cleanup' WHERE id=?", (ident,))
        (folder / "bodies" / f"{ident}.txt").unlink()
    finally:
        index.close()
    index = BodyIndex(folder, "run", config)
    try:
        assert index.diagnostics()["deleted"] == 1
    finally:
        index.close()


def test_committed_copy_preserves_crlf(tmp_path):
    config = settings(tmp_path)["body_store"]
    index = BodyIndex(tmp_path / "run", "run", config)
    item = decode_mirror(mirror(text="a\r\nb"), "run")
    try:
        assert index.accept(item)["status"] == "saved"
        task = index.claim(20)
        assert task["text"] == "a\r\nb"
        v = dict(verdict(task), delete_after_inspection=False)
        index.stage(v)
        index.acknowledge([task["id"]])
        assert index.diagnostics()["retained"] == 1
        assert index.diagnostics()["unmatched"] == 0
    finally:
        index.close()


@pytest.mark.parametrize("identity", [
    {"trial_id": None, "turn_id": None, "attempt_no": None},
    {"trial_id": None},
    {"turn_id": None},
    {"attempt_no": None},
])
def test_unmatched_copy_is_retained_without_pending_work(tmp_path, identity):
    config = settings(tmp_path, max_files=1)["body_store"]
    folder = tmp_path / "run"
    body = "第一行\r\nsecond"
    item = decode_mirror(mirror(**identity, text=body), "run")
    index = BodyIndex(folder, "run", config)
    try:
        accepted = index.accept(item)
        assert accepted["status"] == "saved"
        assert index.claim(20) is None
    finally:
        index.close()

    index = BodyIndex(folder, "run", config)
    try:
        assert index.claim(20) is None
        assert index.verdicts(10) == []
        assert index.accept(item) == {**accepted, "status": "duplicate"}
        assert index.accept(dict(item, text="other")) == {**accepted, "status": "conflict"}
        assert index.accept(dict(item, source_request_id="new"))["status"] == "capacity"
        metrics = index.diagnostics()
        assert metrics["unmatched"] == metrics["retained"] == metrics["saved"] == 1
        assert metrics["pending"] == metrics["uncommitted"] == metrics["peak_pending"] == 0
        assert metrics["body_bytes"] == len(body.encode())
        assert metrics["peak_body_allocated_bytes"] >= metrics["body_bytes"]
        assert tuple(index.db.execute("SELECT files,awaiting FROM occupancy").fetchone()) == (1, 0)
        assert (folder / "bodies" / f"{accepted['id']}.txt").read_bytes() == body.encode()
    finally:
        index.close()


def test_reorders_gateway_chunks_and_detects_copy_gaps():
    first = 'data: {"choices":[{"index":0,"delta":{"content":"A"},"finish_reason":null}]}\n\n'
    second = 'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
    chunks = [{"seq": 2, "data": "data: [DONE]\n\n"}, {"seq": 0, "data": first},
              {"seq": 1, "data": second}, {"seq": 0, "data": first}]
    raw = mirror(protocol="openai-chat-sse", sse_chunks=chunks)
    del raw["text"]
    assert decode_mirror(raw, "run")["text"] == "A"
    assert decode_mirror(raw, "run")["complete"]
    gap = decode_mirror(dict(raw, sse_chunks=chunks[:2]), "run")
    assert (gap["text"], gap["complete"], gap["reason"]) == ("A", False, "stream_gap")
    conflict = decode_mirror(dict(raw, sse_chunks=chunks + [{"seq": 1, "data": "other"}]), "run")
    assert not conflict["complete"] and conflict["reason"] == "malformed_stream"


@pytest.mark.asyncio
async def test_gateway_capacity_authentication_and_stop_drains_admitted_mirror(tmp_path, monkeypatch):
    from urllib.parse import urlsplit

    monkeypatch.setenv("TEST_MIRROR_TOKEN", "gateway-test-token")
    saver = SQLiteSaver(settings(tmp_path, queue_bytes=1024, queue_records=1, gateway_token_env="TEST_MIRROR_TOKEN"))
    handle = await saver.open_body_store("run", tmp_path)
    addr = urlsplit(handle.gateway_endpoint)
    reader, writer = await asyncio.open_connection(addr.hostname, addr.port)
    try:
        document = json.dumps(mirror()).encode()
        writer.write(f"POST /mirror HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(document)}\r\n"
                     "Authorization: Bearer gateway-test-token\r\nExpect: 100-continue\r\n"
                     "Connection: close\r\n\r\n".encode())
        await writer.drain()
        assert b"100 Continue" in await reader.readuntil(b"\r\n\r\n")
        async with aiohttp.ClientSession() as client:
            async with client.post(handle.gateway_endpoint, json=mirror()) as unauthenticated:
                assert unauthenticated.status == 401
            async with client.post(handle.gateway_endpoint, json=mirror(),
                                   headers={"Authorization": "Bearer gateway-test-token"}) as saturated:
                assert saturated.status == 429
        stop = asyncio.create_task(handle.stop_intake())
        writer.write(document)
        await writer.drain()
        assert b'"status":"saved"' in await reader.read()
        await stop
        diag = await handle.diagnostics()
        assert diag["saved"] == diag["rejected_capacity"] == 1
        assert diag["peak_queue_records"] == 1 and diag["peak_queue_bytes"] == len(document)
    finally:
        writer.close()
        await writer.wait_closed()
        await handle.close()


@pytest.mark.parametrize("options", [
    {"max_files": True}, {"queue_bytes": 0}, {"max_bytes": 250}, {"enabled": "yes"},
    {"gateway_host": "0.0.0.0", "gateway_token_env": None}, {"gateway_port": 65536},
    {"gateway_grace_seconds": -1}, {"gateway_grace_seconds": float("nan")}, {"gateway_grace_seconds": True},
    {"gateway_token_env": "${SECRET}"}, {"additional": True},
])
def test_body_settings_reject_invalid_resources(tmp_path, options):
    with pytest.raises(ValueError):
        settings(tmp_path, **options)


def test_atomic_write_failure_leaves_no_charge_or_partial_file(tmp_path, monkeypatch):
    config = settings(tmp_path)["body_store"]
    index = BodyIndex(tmp_path / "run", "run", config)
    item = decode_mirror(mirror(), "run")

    def fail(_):
        raise OSError("write failed")

    try:
        with monkeypatch.context() as patch:
            patch.setattr("perf_benchmark.plugins.saver.sqlite.body_store_index.os.fsync", fail)
            with pytest.raises(OSError, match="write failed"):
                index.accept(item)
        assert index.diagnostics()["saved"] == 0
        assert not list((tmp_path / "run" / "bodies").iterdir())
        assert index.accept(item)["status"] == "saved"
    finally:
        index.close()
