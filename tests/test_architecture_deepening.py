import pytest

from perf_benchmark.core.errors import SSEFramingError
from perf_benchmark.protocols.http import HttpResponseChunk
from perf_benchmark.protocols.sse import SSEFramer


def test_sse_framer_preserves_event_data_and_offsets_across_fragments():
    framer = SSEFramer()
    assert framer.feed(HttpResponseChunk(b"event: message\r\ndata: {\"a\":", 3)) == ()
    frames = framer.feed(HttpResponseChunk(b"1}\r\ndata: line-2\r\n\r\n", 7))
    assert frames[0].event == "message"
    assert frames[0].data == b'{"a":1}\nline-2'
    assert frames[0].received_offset_ns == 7


def test_sse_framer_rejects_incomplete_frame():
    framer = SSEFramer()
    framer.feed(HttpResponseChunk(b"data: partial", 1))
    with pytest.raises(SSEFramingError) as raised:
        framer.finish(2)
    assert raised.value.code == "sse_framing_error"
