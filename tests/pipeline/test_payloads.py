import pytest

from perf_benchmark.pipeline.payloads import (
    CHUNK_BYTES,
    WRITE_BUFFER_BYTES,
    PayloadStore,
    bytes_chunks,
)


async def test_payload_store_bounds_chunks_and_releases_session(tmp_path) -> None:
    store = PayloadStore(tmp_path)
    data = b"x" * (CHUNK_BYTES * 2 + 17)
    request = await store.append(bytes_chunks(data), kind="test.bytes.v1")
    chunks = [chunk async for chunk in store.read(request)]
    assert b"".join(chunks) == data
    assert max(map(len, chunks)) <= CHUNK_BYTES
    assert WRITE_BUFFER_BYTES == 64 * 1024 * 1024

    writer = await store.response_writer("session")
    await writer.write_content("assistant body")
    response = await writer.finish()
    assert b"assistant body" in b"".join([
        chunk async for chunk in store.read(response)
    ])
    await store.release_session("session")
    with pytest.raises(FileNotFoundError):
        _ = [chunk async for chunk in store.read(response)]

    temporary_writer = await store.temporary_writer(kind="test.temporary.v1")
    await temporary_writer.write(b"temporary")
    temporary = await temporary_writer.finish()
    assert b"".join([
        chunk async for chunk in store.read(temporary)
    ]) == b"temporary"
    await store.release(temporary)

    directory = store.directory
    await store.close()
    assert not directory.exists()


def test_turn_domain_has_no_body_fields() -> None:
    from perf_benchmark.core.models import Turn

    fields = set(Turn.__dataclass_fields__)
    assert not {
        "request_messages", "response_messages", "reference_output"
    }.intersection(fields)
