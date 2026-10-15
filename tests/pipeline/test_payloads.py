import pytest

from perf_benchmark.pipeline.preparation import payloads
from perf_benchmark.pipeline.preparation.payloads import BlobStore, PayloadRef


def test_blob_store_appends_seals_and_views_payloads() -> None:
    store = BlobStore()
    first = store.append(b"first")
    empty = store.append(b"")
    second = store.append("中文".encode())

    assert first == PayloadRef(0, 5)
    assert empty == PayloadRef(5, 0)
    assert second == PayloadRef(5, 6)
    with pytest.raises(RuntimeError, match="not sealed"):
        store.view(first)

    store.seal()
    store.seal()
    first_view = store.view(first)
    assert isinstance(first_view, memoryview)
    assert first_view.readonly
    assert bytes(first_view) == b"first"
    assert bytes(store.view(empty)) == b""
    assert bytes(store.view(second)) == "中文".encode()

    first_view.release()
    store.close()
    store.close()
    with pytest.raises(RuntimeError, match="closed"):
        store.view(first)


def test_blob_store_rejects_invalid_lifecycle_and_refs() -> None:
    store = BlobStore()
    ref = store.append(b"payload")
    store.seal()

    with pytest.raises(RuntimeError, match="sealed"):
        store.append(b"late")
    with pytest.raises(ValueError, match="payload reference"):
        store.view(PayloadRef(-1, 1))
    with pytest.raises(ValueError, match="payload reference"):
        store.view(PayloadRef(ref.offset, ref.byte_length + 1))

    store.close()


def test_turn_domain_has_no_body_fields() -> None:
    from perf_benchmark.core.models import Turn

    fields = set(Turn.__dataclass_fields__)
    assert not {
        "request_messages", "response_messages", "reference_output"
    }.intersection(fields)


@pytest.mark.parametrize("ref", [
    None, (0, 1), PayloadRef(True, 1), PayloadRef(0, False),
    PayloadRef(0.0, 1), PayloadRef(0, 1.0), PayloadRef("0", 1),
    PayloadRef(0, "1"), PayloadRef(-1, 1), PayloadRef(0, -1),
    PayloadRef(8, 0), PayloadRef(0, 8),
])
def test_blob_store_rejects_invalid_reference_types_and_bounds(ref) -> None:
    store = BlobStore()
    store.append(b"payload")
    store.seal()
    try:
        with pytest.raises(ValueError, match="invalid payload reference"):
            store.view(ref)
    finally:
        store.close()


@pytest.mark.parametrize("data", [b"", b"first\x00" + "中文".encode()])
def test_blob_store_exports_and_restores_across_instances(tmp_path, data) -> None:
    path = tmp_path / "payloads.bin"
    copy_path = tmp_path / "copy.bin"
    original = BlobStore()
    ref = original.append(data)
    original.seal()
    original.export(path)
    original.export(copy_path)
    original.close()

    assert path.read_bytes() == data
    assert copy_path.read_bytes() == data
    restored = BlobStore()
    restored.restore(path)
    with restored.view(ref) as view:
        assert view.readonly
        assert bytes(view) == data
        if data:
            assert payloads._is_sealed_mapping(view.obj)
            with pytest.raises(TypeError):
                view[0] = 0
        restored.export(copy_path)
        assert copy_path.read_bytes() == data
        assert bytes(view) == data
    with pytest.raises(RuntimeError, match="sealed"):
        restored.append(b"late")
    restored.seal()
    restored.close()
    assert path.read_bytes() == data


def test_blob_store_rejects_restore_into_nonempty_sealed_or_closed_store(tmp_path) -> None:
    path = tmp_path / "payloads.bin"
    path.write_bytes(b"cached")
    nonempty = BlobStore()
    nonempty.append(b"original")
    sealed = BlobStore()
    sealed.seal()
    closed = BlobStore()
    closed.close()
    try:
        for store in (nonempty, sealed):
            with pytest.raises(RuntimeError, match="empty and unsealed"):
                store.restore(path)
        with pytest.raises(RuntimeError, match="closed"):
            closed.restore(path)
        nonempty.seal()
        assert bytes(nonempty.view(PayloadRef(0, 8))) == b"original"
    finally:
        nonempty.close()
        sealed.close()


def test_blob_store_failed_restore_preserves_empty_store_and_closes_candidate(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "payloads.bin"
    path.write_bytes(b"cached")
    store = BlobStore()
    original_stream = store._stream
    candidate_streams = []
    real_open = open

    def capture_open(*args, **kwargs):
        stream = real_open(*args, **kwargs)
        candidate_streams.append(stream)
        return stream

    def fail_mapping(*args, **kwargs):
        raise OSError("mapping failed")

    monkeypatch.setattr(payloads, "open", capture_open, raising=False)
    with monkeypatch.context() as patch:
        patch.setattr(payloads.mmap, "mmap", fail_mapping)
        with pytest.raises(OSError, match="mapping failed"):
            store.restore(path)
    assert candidate_streams[0].closed
    assert store._stream is original_stream
    assert not original_stream.closed
    store.append(b"usable")
    store.seal()
    assert bytes(store.view(PayloadRef(0, 6))) == b"usable"
    store.close()


def test_blob_store_export_requires_open_sealed_store(tmp_path) -> None:
    store = BlobStore()
    path = tmp_path / "payloads.bin"
    with pytest.raises(RuntimeError, match="not sealed"):
        store.export(path)
    assert not path.exists()
    store.close()
    with pytest.raises(RuntimeError, match="closed"):
        store.export(path)
