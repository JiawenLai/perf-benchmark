import pytest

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
