import pytest

from perf_benchmark.runtime.http import ReceivedChunk
from perf_benchmark.runtime.sse import MAX_EVENT_BYTES, SSEDecoder, SSEEvent


def test_events_wait_for_blank_line_and_keep_completion_chunk_time():
    decoder = SSEDecoder()
    assert list(decoder.feed(ReceivedChunk(b"data: first\n", 10))) == []
    assert list(decoder.feed(ReceivedChunk(b"\ndata: second\n\n", 20))) == [
        SSEEvent("message", "first", "", None, 20),
        SSEEvent("message", "second", "", None, 20),
    ]
    decoder.finish()


@pytest.mark.parametrize("ending", [b"\n", b"\r\n", b"\r"])
def test_utf8_bom_and_line_endings_can_be_split_at_every_byte(ending):
    decoder = SSEDecoder()
    source = b"\xef\xbb\xbfdata: " + "你好".encode() + ending + b"data: world" + ending * 2
    events = []
    for index, byte in enumerate(source):
        events.extend(decoder.feed(ReceivedChunk(bytes([byte]), index)))
    expected_ns = len(source) - (2 if ending == b"\r\n" else 1)
    assert events == [SSEEvent("message", "你好\nworld", "", None, expected_ns)]
    decoder.finish()


def test_standard_fields_persist_without_reconnecting_or_parsing_data():
    decoder = SSEDecoder()
    events = list(decoder.feed(ReceivedChunk(
        b": ping\nevent: ignored\nid: first\nretry: 25\n\n"
        b"event: custom\nid: forbidden\x00id\nretry: +5\nunknown: x\n"
        b"data:  not json\ndata\n\n"
        b"id\nevent\nretry: 30\ndata:\n\n"
        b"data: [DONE]\n\n",
        10,
    )))
    assert events == [
        SSEEvent("custom", " not json\n", "first", 25, 10),
        SSEEvent("message", "", "", 30, 10),
        SSEEvent("message", "[DONE]", "", 30, 10),
    ]
    decoder.finish()


@pytest.mark.parametrize("lines", [False, True])
def test_size_limit_covers_incomplete_lines_and_multiline_events(lines):
    decoder = SSEDecoder()
    fragment = b"data: " + b"x" * 1024 + (b"\n" if lines else b"")
    with pytest.raises(RuntimeError, match="SSE event exceeds 1 MiB"):
        for _ in range(1024):
            list(decoder.feed(ReceivedChunk(fragment, 10)))
    decoder.finish()


@pytest.mark.parametrize("tail", [b"data: unfinished", b"data: unfinished\n", b"\xef\xbb"])
def test_finish_discards_incomplete_event_and_closes_decoder(tail):
    decoder = SSEDecoder()
    assert list(decoder.feed(ReceivedChunk(tail, 10))) == []
    assert decoder.finish() is None
    decoder.finish()
    with pytest.raises(RuntimeError, match="finished"):
        list(decoder.feed(ReceivedChunk(b"\n\n", 20)))


def test_cr_dispatches_immediately_and_following_lf_is_not_an_extra_event():
    decoder = SSEDecoder()
    assert list(decoder.feed(ReceivedChunk(b"data: x\r\r", 10))) == [
        SSEEvent("message", "x", "", None, 10),
    ]
    assert list(decoder.feed(ReceivedChunk(b"", 15))) == []
    assert list(decoder.feed(ReceivedChunk(b"\ndata: y\r", 20))) == []
    assert list(decoder.feed(ReceivedChunk(b"\n\r", 30))) == [
        SSEEvent("message", "y", "", None, 30),
    ]
    decoder.finish()


def test_size_limit_resets_per_event_and_preserves_prefix_before_error():
    decoder = SSEDecoder()
    large = b"data: " + b"x" * (MAX_EVENT_BYTES - 6)
    for _ in range(2):
        events = list(decoder.feed(ReceivedChunk(large + b"\n\n", 10)))
        assert len(events) == 1
        assert len(events[0].data) == MAX_EVENT_BYTES - 6
    events = decoder.feed(ReceivedChunk(b"data: ok\n\n" + large + b"x", 20))
    assert next(events) == SSEEvent("message", "ok", "", None, 20)
    with pytest.raises(RuntimeError, match="exceeds 1 MiB"):
        next(events)
    decoder.finish()


def test_utf8_replacement_and_non_linebreak_unicode_are_standard_data():
    decoder = SSEDecoder()
    source = b"data: \xff" + "\u2028\u0085\ufeff".encode() + b"\n\n"
    assert list(decoder.feed(ReceivedChunk(source, 10))) == [
        SSEEvent("message", "\ufffd\u2028\u0085\ufeff", "", None, 10),
    ]
    decoder.finish()
