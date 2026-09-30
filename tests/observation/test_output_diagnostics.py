"""Output diagnostics have a bounded, lossy lifetime outside formal results."""
from dataclasses import asdict, replace
import socket

import pytest

from perf_benchmark.core.observation import ClockAnchor, ObservationSettings
from perf_benchmark.integrations.observation_export import sampled_output_span
from perf_benchmark.runtime.observation import ObservationRuntime
from tests.observation.test_request_timeline import attempt, compute, MONO


def test_delivery_failure_preserves_all_formal_metrics(caplog):
    source = attempt(True)
    samples = []
    ordinary = compute(source)
    result = compute(source, samples)
    assert result == ordinary and len(samples) == 1
    class Broken:
        def append(self, _):
            raise OSError('diagnostic failure')
    assert compute(source, Broken()) == ordinary
    assert 'diagnostic delivery failed' in caplog.text
    samples.clear()
    compute(replace(source, response_samples=(), output_event_count=0), samples)
    assert samples == []


def test_child_span_is_linked_precise_truncated_and_not_a_token():
    samples = []
    compute(attempt(True), samples)
    anchor = ClockAnchor(MONO, 1000_000_000_000, 7)
    packet = asdict(samples[0])
    span = sampled_output_span(packet, anchor)
    assert span.parent.span_id == int(samples[0].trace.span_id, 16)
    assert span.context.trace_id == int(samples[0].trace.trace_id, 16)
    assert span.context.span_id == sampled_output_span(packet, anchor).context.span_id
    assert len(span.events) == 512
    assert span.events[-1].timestamp == anchor.unix(samples[0].timestamps_ns[-1])
    assert span.attributes['benchmark.event_semantics'] == 'output_event_not_token'
    assert span.attributes['benchmark.evidence'] == 'pre_commit_diagnostic'
    assert span.attributes['benchmark.outputs_truncated'] is True
    for change in ({'timestamps_ns':[]}, {'timestamps_ns':[1]*513}, {'truncated':False},
                   {'trace':{**packet['trace'],'sampled':False}}, {'output_event_count':1}):
        with pytest.raises(ValueError):
            sampled_output_span({**packet,**change},anchor)


def test_datagram_limit_congestion_and_exit_are_diagnostic_only():
    samples = []
    compute(attempt(True), samples)
    runtime = ObservationRuntime(ObservationSettings(enabled=True,trace_enabled=True))
    parent, child = socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
    for channel in (parent, child):
        channel.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,32768)
        channel.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,65536)
    parent.setblocking(False)
    child.settimeout(.2)
    runtime.channel = parent
    try:
        runtime.sampled_output(samples[0])
        assert len(child.recv(32768)) < 32768 and runtime.outputs_sent == 1
        assert not runtime.notify({'oversized':'x'*32768},maximum=32768)
        for _ in range(1000):
            runtime.sampled_output(samples[0])
        assert runtime.outputs_dropped > 0
        parent.close()
        runtime.sampled_output(samples[0])
        assert runtime.outputs_sent + runtime.outputs_dropped == 1002
    finally:
        parent.close()
        child.close()
