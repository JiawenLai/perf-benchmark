"""The retained Chat assembly code serves offline recorded workloads too."""
import json

import pytest

from perf_benchmark.core.models import Session, Turn
from perf_benchmark.pipeline.preparation.payloads import BlobStore
from perf_benchmark.plugins.executor.openai_chat.content import read_chat_request


@pytest.mark.parametrize('fault', [None, 'missing_response', 'not_in_session', 'live'])
def test_recorded_chat_reconstruction_releases_all_body_views(fault):
    store = BlobStore()
    question = {'role': 'user', 'content': 'first'}
    answer = {'role': 'assistant', 'content': 'answer'}
    followup = {'role': 'user', 'content': 'second'}
    first = Turn(id='first', request_payload_ref=store.append(json.dumps(question).encode()),
                 recorded_response_payload_ref=store.append(json.dumps(answer).encode()),
                 context_mode='recorded')
    current = Turn(id='current', request_payload_ref=store.append(json.dumps(followup).encode()),
                   context_mode='live' if fault == 'live' else 'recorded')
    if fault == 'missing_response':
        first.recorded_response_payload_ref = None
    session = Session(turns=[first] if fault == 'not_in_session' else [first, current], id="session-fixture-24")
    store.seal()
    try:
        if fault:
            with pytest.raises((ValueError, RuntimeError), match='unavailable|not part|live history'):
                read_chat_request(session, current, store)
        else:
            assert read_chat_request(session, current, store) == {'messages': [question, answer, followup]}
    finally:
        # mmap.close would raise BufferError if reconstruction retained a view.
        store.close()
