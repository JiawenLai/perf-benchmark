import asyncio
import json

import pytest

from perf_benchmark.pipeline.payloads import (
    CHUNK_BYTES,
    RESPONSE_WRITE_BUFFER_BYTES,
    WRITE_BUFFER_BYTES,
    PayloadStore,
    bytes_chunks,
)


async def test_payload_store_bounds_chunks_and_releases_session(tmp_path) -> None:
    store = PayloadStore(tmp_path)
    data = b"x" * (CHUNK_BYTES * 2 + 17)
    request = await store.append(bytes_chunks(data))
    with pytest.raises(RuntimeError, match="not sealed"):
        store.read(request)
    await store.seal_requests()
    await store.seal_requests()
    chunks = [chunk async for chunk in store.read(request)]
    assert b"".join(chunks) == data
    assert max(map(len, chunks)) <= CHUNK_BYTES
    assert WRITE_BUFFER_BYTES == 64 * 1024 * 1024

    writer = await store.response_writer("session")
    content = ('assistant "body" \\ newline\n\u4e2d' * 600)
    assert len(content.encode()) > RESPONSE_WRITE_BUFFER_BYTES
    await writer.write_content(content)
    response = await writer.finish()
    stored = b"".join([
        chunk async for chunk in store.read(response)
    ])
    assert json.loads(stored)["content"] == content
    await store.release_session("session")
    with pytest.raises(FileNotFoundError):
        _ = [chunk async for chunk in store.read(response)]

    temporary_writer = await store.temporary_writer()
    await temporary_writer.write(b"temporary")
    temporary = await temporary_writer.finish()
    assert b"".join([
        chunk async for chunk in store.read(temporary)
    ]) == b"temporary"
    await store.release(temporary)

    directory = store.directory
    await store.close()
    assert not directory.exists()


async def test_payload_store_appends_many_payloads_with_contiguous_refs(tmp_path) -> None:
    store = PayloadStore(tmp_path)
    values = (
        b'{"first":1}',
        b"x" * (CHUNK_BYTES + 17),
        "中文正文".encode(),
    )

    refs = await store.append_many(tuple(bytes_chunks(value) for value in values))
    following = await store.append(bytes_chunks(b"after"))
    await store.seal_requests()
    assert [ref.value for ref in refs] == [
        f"request:0:{len(values[0])}",
        f"request:{len(values[0])}:{len(values[1])}",
        f"request:{len(values[0]) + len(values[1])}:{len(values[2])}",
    ]
    stored = []
    for ref in refs:
        stored.append(b"".join([chunk async for chunk in store.read(ref)]))
    assert stored == list(values)

    assert following.value == f"request:{sum(map(len, values))}:5"
    assert b"".join([chunk async for chunk in store.read(following)]) == b"after"
    with pytest.raises(RuntimeError, match="is sealed"):
        await store.append(bytes_chunks(b"late"))
    await store.close()


async def test_payload_store_append_matches_single_item_append_many(tmp_path) -> None:
    first = PayloadStore(tmp_path / "first")
    second = PayloadStore(tmp_path / "second")
    value = b"same payload"

    append_ref = await first.append(bytes_chunks(value))
    append_many_ref, = await second.append_many((bytes_chunks(value),))

    assert append_ref == append_many_ref
    await first.close()
    await second.close()


async def test_payload_store_reads_requests_concurrently_after_seal(tmp_path) -> None:
    store = PayloadStore(tmp_path)
    values = tuple(
        bytes([index]) * (CHUNK_BYTES + index)
        for index in range(32)
    )
    refs = await store.append_many(tuple(bytes_chunks(value) for value in values))
    await store.seal_requests()

    async def read(ref):
        return b"".join([chunk async for chunk in store.read(ref)])

    assert list(await asyncio.gather(*(read(ref) for ref in refs))) == list(values)
    await store.close()


async def test_payload_store_materializes_whole_refs(
    tmp_path,
) -> None:
    store = PayloadStore(tmp_path)
    first, second = await store.append_many((
        bytes_chunks(b"first"), bytes_chunks(b"second"),
    ))
    await store.seal_requests()
    assert await store.materialize_many((first, second)) == (
        b"first", b"second",
    )
    await store.close()


def test_turn_domain_has_no_body_fields() -> None:
    from perf_benchmark.core.models import Turn

    fields = set(Turn.__dataclass_fields__)
    assert not {
        "request_messages", "response_messages", "reference_output"
    }.intersection(fields)
