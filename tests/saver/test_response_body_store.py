import asyncio
from urllib.parse import urlsplit

import aiohttp
import orjson
import pytest

from perf_benchmark.plugins.saver.sqlite import parse_settings
from perf_benchmark.plugins.saver.sqlite.body_store import BodyStoreHandle
from perf_benchmark.plugins.saver.sqlite.body_store_index import BodyIndex


def settings(**options):
    return parse_settings({"path": "run.sqlite", "body_store": {"enabled": True, **options}})["body_store"]


def sample(**options):
    return dict({"trial_id": "trial", "turn_id": "turn", "attempt_no": 1, "protocol": "openai-chat",
                 "text": "第一行\nsecond line", "complete": True, "reason": None}, **options)


def verdict(task, status="pass"):
    return {"id": task["id"], "lease": task["lease"], "status": status,
            "has_issue": False, "confidence": .8 if status == "review" else 1.0,
            "threshold": .8, "modelid": "judge", "reason": None, "config_id": "cfg",
            "inspector_version": "1", "inspected_at": "2026-11-20T03:00:00Z",
            "delete_after_inspection": True}


def test_durable_recovery_and_capacity(tmp_path):
    config = settings(max_files=1, review_max_bytes=1)
    store = BodyIndex(tmp_path / "run", "run", config)
    item = sample()
    accepted = store.accept(item)
    assert store.accept(item)["status"] == "duplicate"
    assert store.accept(dict(item, text="other"))["status"] == "conflict"
    assert store.accept(dict(item, attempt_no=2))["status"] == "capacity"
    task, = store.claim(60, 1)
    store.stage([verdict(task, "review")])
    assert store.verdicts(2)[0]["id"] == accepted["id"]
    store.close()

    store = BodyIndex(tmp_path / "run", "run", config)
    try:
        assert store.claim(60, 1) == []
        assert store.verdicts(2)[0]["status"] == "review"
        store.acknowledge([task["id"]])
        assert store.diagnostics()["review_pending"] == 1
        assert list((tmp_path / "run" / "bodies").glob("*.txt"))[0].read_text() == task["text"]
        store.acknowledge([task["id"]])
        assert store.pending() == 0
    finally:
        store.close()


@pytest.mark.asyncio
async def test_private_saver_process_lease_and_commit(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings(max_files=1))
    try:
        assert handle.settings["max_files"] == 1
        assert urlsplit(handle.endpoint).hostname == "127.0.0.1"
        assert (folder / "index.sqlite").is_file()
        async with aiohttp.ClientSession() as client:
            async def post(action, data):
                async with client.post(handle.endpoint + "/" + action, json=data) as response:
                    return response.status, await response.json()

            assert await handle.save(orjson.dumps(sample())) == "saved"
            assert await handle.save(orjson.dumps(sample())) == "duplicate"
            assert await handle.save(orjson.dumps(sample(text="other"))) == "conflict"
            assert await handle.save(orjson.dumps(sample(attempt_no=2))) == "capacity"
            _, (expired,) = await post("claim", {"lease_seconds": 1, "limit": 1})
            assert expired["text"] == sample()["text"]
            await asyncio.sleep(1.05)
            _, (current,) = await post("claim", {"lease_seconds": 60, "limit": 1})
            assert expired["lease"] != current["lease"]
            assert await post("verdict", {"items": [verdict(expired)]}) == (200, {"stale": 1})
            assert await post("verdict", {"items": [verdict(current)]}) == (200, {"stale": 0})
            record, = await handle.verdicts(10)
            assert (record["run_id"], record["trial_id"], record["turn_id"], record["attempt_no"],
                    record["protocol"], record["source_request_id"], record["traceparent"]) == (
                "run", "trial", "turn", 1, "openai-chat", "turn:1", None)
            body = next((folder / "bodies").glob("*.txt"))
            assert body.read_text() == current["text"]
            await handle.acknowledge([current["id"]])
            assert not body.exists()
            assert await handle.pending() == 0
            await handle.stop_intake()
            assert await handle.save(orjson.dumps(sample(attempt_no=2))) == "intake_stopped"
    finally:
        await handle.close()
    assert {p.name for p in folder.iterdir()} == {"index.sqlite", "bodies", "review"}


@pytest.mark.asyncio
async def test_concurrent_claims_and_per_record_retention(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings())
    try:
        for i in range(1, 6):
            assert await handle.save(orjson.dumps(sample(attempt_no=i, text=str(i)))) == "saved"
        await handle.stop_intake()
        async with aiohttp.ClientSession() as client:
            async def claim():
                async with client.post(handle.endpoint + "/claim", json={"limit": 1, "lease_seconds": 60}) as response:
                    return await response.json()

            groups = await asyncio.gather(*(claim() for _ in range(5)))
            tasks = [task for group in groups for task in group]
            assert {task["text"] for task in tasks} == {"1", "2", "3", "4", "5"}
            assert await claim() == []
            for task, status in zip(tasks, ("pass", "issue", "review", "error")):
                data = verdict(task, status)
                if status == "issue":
                    data["has_issue"] = True
                if status == "error":
                    data.update(has_issue=None, confidence=None, reason="inspection_error")
                async with client.post(handle.endpoint + "/verdict", json={"items": [data]}) as response:
                    assert response.status == 200

        def body(task, place="bodies"):
            return folder / place / (task["id"] + ".txt")

        await handle.acknowledge([tasks[0]["id"]])
        assert not body(tasks[0]).exists()
        assert body(tasks[1]).read_text() == tasks[1]["text"]
        await handle.acknowledge([task["id"] for task in tasks[1:4]])
        assert await handle.pending() == 1
    finally:
        await handle.close()
    assert not body(tasks[1]).exists()
    for task in tasks[2:4]:
        assert body(task, "review").read_text() == task["text"]
    assert body(tasks[4]).read_text() == tasks[4]["text"]


@pytest.mark.asyncio
async def test_stop_drains_an_admitted_save_and_rejects_overflow(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings(queue_records=1))
    address = urlsplit(handle.endpoint)
    try:
        reader, writer = await asyncio.open_connection(address.hostname, address.port)
        try:
            payload = orjson.dumps(sample())
            writer.write(f"POST {address.path}/save HTTP/1.1\r\nHost: localhost\r\nContent-Length: {len(payload)}\r\n"
                         "Expect: 100-continue\r\nConnection: close\r\n\r\n".encode())
            await writer.drain()
            assert b"100 Continue" in await reader.readuntil(b"\r\n\r\n")
            assert await handle.save(orjson.dumps(sample(attempt_no=2))) == "capacity"
            stop = asyncio.create_task(handle.stop_intake())
            async with asyncio.timeout(5):
                while await handle.save(orjson.dumps(sample(attempt_no=3))) != "intake_stopped":
                    await asyncio.sleep(0)
                assert not stop.done()
                writer.write(payload)
                await writer.drain()
                assert b'"status":"saved"' in await reader.read()
                await stop
            assert await handle.pending() == 1
        finally:
            writer.close()
            await writer.wait_closed()
    finally:
        await handle.close()


@pytest.mark.asyncio
async def test_save_rejects_forged_identity_and_storage_failure(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings())
    try:
        for invalid in (sample(run_id="another"), sample(turn_id=None), sample(attempt_no=False)):
            with pytest.raises(RuntimeError, match="HTTP 400"):
                await handle.save(orjson.dumps(invalid))
        (folder / "bodies").rmdir()
        with pytest.raises(RuntimeError, match="HTTP 503"):
            await handle.save(orjson.dumps(sample()))
        diagnostics = await handle.diagnostics()
        assert diagnostics["invalid"] == 3
        assert diagnostics["io_error"] == 1
        assert diagnostics["saved"] == diagnostics["pending"] == 0
    finally:
        await handle.close()


@pytest.mark.asyncio
async def test_saver_never_writes_through_a_replaced_body_directory(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings())
    try:
        outside = tmp_path / "other"
        outside.mkdir()
        (folder / "bodies").rmdir()
        (folder / "bodies").symlink_to(outside, target_is_directory=True)
        with pytest.raises(RuntimeError, match="HTTP 503"):
            await handle.save(orjson.dumps(sample()))
        assert not list(outside.iterdir())
        assert await handle.pending() == 0
    finally:
        await handle.close()


def test_delete_releases_slots_under_sustained_ack_and_index_is_bounded(tmp_path):
    config = settings(max_bytes=512 << 10, max_files=1)
    store = BodyIndex(tmp_path / "run", "run", config)
    try:
        oldest_id = None
        for number in range(1, 1001):
            item = sample(attempt_no=number)
            record = store.accept(item)
            assert record["status"] == "saved"
            oldest_id = oldest_id or record["id"]
            task, = store.claim(10, 1)
            store.stage([verdict(task)])
            store.acknowledge([task["id"]])
        metrics = store.diagnostics()
        assert metrics["peak_pending"] == 1 and metrics["peak_body_allocated_bytes"] >= len(sample()["text"].encode())
        assert metrics["retired_tombstones"] > 500
        assert metrics["saved"] == metrics["deleted"] == 1000
        assert not list((tmp_path / "run" / "bodies").iterdir())
        assert store.accept(item)["status"] == "duplicate"
        replay = store.accept(sample())
        assert replay["status"] == "saved" and replay["id"] == oldest_id
        assert sum(p.stat().st_blocks * 512 for p in (tmp_path / "run").rglob("*")) < config["max_bytes"]
    finally:
        store.close()


def test_reconcile_after_rename_or_unlink_before_state_commit(tmp_path):
    config = settings()
    folder = tmp_path / "run"
    index = BodyIndex(folder, "run", config)
    ident = index.accept(sample())["id"]
    task, = index.claim(20, 1)
    index.stage([verdict(task, "review")])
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
        ident = index.accept(sample(attempt_no=2))["id"]
        task, = index.claim(20, 1)
        index.stage([verdict(task)])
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
    config = settings()
    index = BodyIndex(tmp_path / "run", "run", config)
    item = sample(text="a\r\nb")
    try:
        assert index.accept(item)["status"] == "saved"
        task, = index.claim(20, 1)
        assert task["text"] == "a\r\nb"
        v = dict(verdict(task), delete_after_inspection=False)
        index.stage([v])
        index.acknowledge([task["id"]])
        assert index.diagnostics()["retained"] == 1
        assert index.diagnostics()["unmatched"] == 0
    finally:
        index.close()


@pytest.mark.parametrize("options", [
    {"max_files": True}, {"queue_bytes": 0}, {"max_bytes": 250}, {"enabled": "yes"},
    {"memory_bytes": True}, {"memory_bytes": 0}, {"memory_bytes": 31, "max_body_bytes": 32},
    {"path": "other"}, {"gateway_host": "127.0.0.1"}, {"gateway_port": 0},
    {"gateway_grace_seconds": 1}, {"gateway_token_env": None}, {"additional": True},
])
def test_body_settings_reject_invalid_resources(options):
    with pytest.raises(ValueError):
        settings(**options)


def test_capture_memory_budget():
    assert settings()["memory_bytes"] == 256 << 20
    assert settings(memory_bytes=6, max_body_bytes=6)["memory_bytes"] == 6


@pytest.mark.asyncio
async def test_queued_bytes_uses_utf8_text_size_not_wire_size(tmp_path):
    handle = await BodyStoreHandle.start("run", tmp_path / "run" / "response-bodies",
                                         settings(queue_bytes=6, max_body_bytes=32))
    try:
        assert await handle.save(orjson.dumps(sample(text="你好!"))) == "capacity"
        assert await handle.save(orjson.dumps(sample(text="你好"))) == "saved"
    finally:
        await handle.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("obstacle", ["old", "directory_symlink", "run_symlink"])
async def test_start_refuses_existing_bodies_or_redirected_paths(tmp_path, obstacle):
    folder = tmp_path / "run" / "response-bodies"
    other = tmp_path / "other"
    other.mkdir()
    if obstacle == "run_symlink":
        folder.parent.symlink_to(other, target_is_directory=True)
    elif obstacle == "directory_symlink":
        folder.parent.mkdir()
        folder.symlink_to(other, target_is_directory=True)
    else:
        (folder / "bodies").mkdir(parents=True)
        (folder / "bodies" / "old.txt").write_text("old")

    with pytest.raises((ValueError, FileExistsError)):
        handle = await BodyStoreHandle.start("run", folder, settings())
        await handle.close()
    assert not list(other.iterdir())
    if obstacle == "old":
        assert (folder / "bodies" / "old.txt").read_text() == "old"


@pytest.mark.asyncio
async def test_save_bounds_and_incomplete_body(tmp_path):
    folder = tmp_path / "run" / "response-bodies"
    handle = await BodyStoreHandle.start("run", folder, settings(max_body_bytes=6, queue_bytes=1024))
    try:
        assert await handle.save(orjson.dumps(sample(text="你好!"))) == "capacity"
        assert await handle.save(orjson.dumps(sample(text="a" * 1024))) == "capacity"
        data = sample(text="你好", complete=False, reason="interrupted")
        assert await handle.save(orjson.dumps(data)) == "saved"
        async with aiohttp.ClientSession() as client:
            async with client.post(handle.endpoint + "/claim", json={"limit": 1, "lease_seconds": 60}) as response:
                task, = await response.json()
        assert (task["text"], task["complete"], task["reason"]) == ("你好", False, "interrupted")
        diagnostics = await handle.diagnostics()
        assert diagnostics["saved"] == 1 and diagnostics["rejected_capacity"] == 2
    finally:
        await handle.close()


def test_atomic_write_failure_leaves_no_charge_or_partial_file(tmp_path, monkeypatch):
    config = settings()
    index = BodyIndex(tmp_path / "run", "run", config)
    item = sample()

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


def test_bounded_claims_and_durable_batch_cleanup(tmp_path):
    store = BodyIndex(tmp_path, "run", settings())
    try:
        for number in range(1, 7):
            store.accept(sample(attempt_no=number))
        statements = []
        store.db.set_trace_callback(statements.append)
        tasks = store.claim(60, 5)
        assert len(tasks) == 5 and len({t["id"] for t in tasks}) == 5
        assert statements.count("COMMIT") == 1
        statements.clear()
        stale = {**verdict(tasks[0]), "lease": "expired"}
        assert store.stage([stale, *map(verdict, tasks)]) == 1
        assert statements.count("COMMIT") == 1
        assert len(store.verdicts(10)) == 5
        assert len(list((tmp_path / "bodies").iterdir())) == 6
        statements.clear()
        store.acknowledge([t["id"] for t in tasks[:4]])
        assert statements.count("COMMIT") == 2
        assert store.pending() == 2
        assert (tmp_path / "bodies" / (tasks[4]["id"] + ".txt")).exists()
        assert store.diagnostics()["deleted"] == 4
    finally:
        store.close()


def test_claim_byte_budget_and_large_answer_progress(tmp_path):
    store = BodyIndex(tmp_path, "run", settings())
    try:
        texts = ["一" * 200_000, "二" * 200_000, "x" * (2 << 20), "small"]
        for number, text in enumerate(texts, 1):
            store.accept(sample(attempt_no=number, text=text))
        for invalid in (0, -1, True, 129):
            with pytest.raises(ValueError):
                store.claim(60, invalid)
        for expected in texts:
            task, = store.claim(60, 16)
            assert task["text"] == expected
        assert store.claim(60, 1) == []
    finally:
        store.close()


def test_interrupted_cleanup_replays_only_acknowledged_files(tmp_path, monkeypatch):
    folder = tmp_path / "run"
    store = BodyIndex(folder, "run", settings())
    try:
        for attempt in range(1, 5):
            store.accept(sample(attempt_no=attempt))
        tasks = store.claim(60, 4)
        store.stage([verdict(t) for t in tasks])
        files = [folder / "bodies" / (t["id"] + ".txt") for t in tasks]
        unlink = type(folder).unlink

        def interrupt(path, **kwargs):
            if path == files[1]:
                raise OSError("simulated interruption")
            return unlink(path, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(type(folder), "unlink", interrupt)
            with pytest.raises(OSError, match="simulated interruption"):
                store.acknowledge([t["id"] for t in tasks[:3]])
        assert not files[0].exists() and files[1].exists()
    finally:
        store.close()

    store = BodyIndex(folder, "run", settings())
    try:
        assert store.diagnostics()["deleted"] == 3
        assert list((folder / "bodies").iterdir()) == [files[3]]
        assert [r["id"] for r in store.verdicts(10)] == [tasks[3]["id"]]
    finally:
        store.close()


def test_invalid_verdict_rolls_back_before_moving_review_files(tmp_path):
    store = BodyIndex(tmp_path, "run", settings())
    try:
        store.accept(sample())
        store.accept(sample(attempt_no=2))
        first, second = store.claim(60, 2)
        with pytest.raises(ValueError, match="invalid verdict"):
            store.stage([verdict(first, "review"), {}])
        assert not store.verdicts(10)
        assert len(list((tmp_path / "bodies").iterdir())) == 2
        assert not list((tmp_path / "review").iterdir())
        assert store.stage([verdict(first, "review"), verdict(second)]) == 0
        assert len(store.verdicts(10)) == 2
    finally:
        store.close()
