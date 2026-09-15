from types import SimpleNamespace
from pathlib import Path
from datetime import datetime

import pytest

from perf_benchmark.plugins.normalization.production_trace import ProductionTraceNormalization, parse_settings


def normalizer(monkeypatch, source, seed=7):
    monkeypatch.setattr('perf_benchmark.plugins.normalization.production_trace.ModelTokenizer',
                        lambda *args, **kwargs: SimpleNamespace(ordinary=list(range(1, 100)), fingerprint='target-tokenizer'))
    plugin = ProductionTraceNormalization(parse_settings({'source': source, 'tokenizer_path': 'model', 'max_context_tokens': 4096}))
    plugin.prepare(SimpleNamespace(base_dir=Path('.'), seed=seed))
    return plugin


def test_prefix_identity_includes_ancestors_and_seed(monkeypatch):
    plugin = normalizer(monkeypatch, 'qwen-bailian')
    row = {'chat_id': 1, 'parent_chat_id': -1, 'turn': 0, 'timestamp': 1.5,
           'input_length': 40, 'output_length': 3, 'hash_ids': [10, 20]}
    def prompt(record, index=0):
        request = list(plugin.normalize_record(record, index))[0].request
        assert isinstance(request, dict)
        return request['prompt']
    first = prompt(row)
    assert prompt(row) == first
    assert prompt(row, 1)[:32] == first[:32]
    assert prompt({**row, 'hash_ids': [11, 20]})[16:32] != first[16:32]
    assert prompt({**row, 'hash_ids': [10, 21]})[:16] == first[:16]
    assert prompt(row, 1)[32:] != first[32:]
    plugin.seed = 8
    assert prompt(row) != first
    assert len(first) == 40 and 0 not in first


@pytest.mark.parametrize('source,record,expected,branch', [
    ('mooncake', {'timestamp': 1234, 'input_length': 8, 'output_length': 2, 'hash_ids': [9]}, 1.234, None),
    ('burstgpt', {'Timestamp': 1.234, 'Request tokens': 8, 'Response tokens': 2, 'Log Type': 'API log', 'Session ID': 123}, 1.234, None),
    ('burstgpt', {'Timestamp': 1.234, 'Request tokens': 8, 'Response tokens': 2, 'Log Type': 'Conversation log', 'Session ID': 123}, 1.234, '123'),
    ('azure-2024', {'TIMESTAMP': '2024-01-01 00:00:00.000000', 'ContextTokens': 8, 'GeneratedTokens': 2}, 1704067200, None),
    ('azure-2024', {'TIMESTAMP': datetime(2024, 1, 1), 'ContextTokens': 8, 'GeneratedTokens': 2}, 1704067200, None),
])
def test_source_units_lengths_and_no_invented_sessions(monkeypatch, source, record, expected, branch):
    plugin = normalizer(monkeypatch, source)
    first = list(plugin.normalize_record(record, 0))[0]
    second = list(plugin.normalize_record(record, 1))[0]
    assert first.created_at is not None and isinstance(first.request, dict)
    assert first.created_at.timestamp() == pytest.approx(expected)
    assert first.source_session_id == branch
    assert first.session_id != second.session_id
    assert first.requested_output_tokens == 2 and len(first.request['prompt']) == 8
    assert first.metadata['quality_status'] == 'not_applicable'


@pytest.mark.parametrize('change', [{'input_length': 4096}, {'output_length': 0}, {'input_length': True}, {'hash_ids': [1, 2]}])
def test_invalid_lengths_blocks_are_rejected_without_truncation(monkeypatch, change):
    plugin = normalizer(monkeypatch, 'qwen-bailian')
    row = {'chat_id': 1, 'parent_chat_id': -1, 'turn': 0, 'timestamp': 0,
           'input_length': 8, 'output_length': 3, 'hash_ids': [10]}
    with pytest.raises((TypeError, ValueError)):
        list(plugin.normalize_record({**row, **change}, 0))


def test_servegen_uses_declared_lengths_not_anonymous_token_arrays(monkeypatch):
    plugin = normalizer(monkeypatch, 'servegen')
    row = {'request_id': 4, 'timestamp': 2.5, 'input_tokens': 20, 'output_tokens': 8, 'reason_ratio': 0.75}
    draft = list(plugin.normalize_record(row, 0))[0]
    assert isinstance(draft.request, dict)
    assert len(draft.request['prompt']) == 20
    assert draft.requested_output_tokens == 8
    assert draft.metadata['content_kind'] == 'statistically_synthetic'
    assert draft.metadata['source_reason_ratio'] == 0.75
    with pytest.raises(ValueError, match='multimodal'):
        list(plugin.normalize_record({**row, 'image_tokens': [128]}, 1))


def test_agentx_prefixes_are_session_scoped_and_root_arrivals_explicit(monkeypatch):
    monkeypatch.setattr('perf_benchmark.plugins.normalization.production_trace.ModelTokenizer',
                        lambda *args, **kwargs: SimpleNamespace(ordinary=list(range(1, 100)), fingerprint='target'))
    settings = {'source': 'agentx', 'tokenizer_path': 'model', 'max_context_tokens': 4096}
    with pytest.raises(ValueError, match='root_interval_s'):
        parse_settings(settings)
    plugin = ProductionTraceNormalization(parse_settings({**settings, 'root_interval_s': 2.0}))
    plugin.prepare(SimpleNamespace(base_dir=Path('.'), seed=7))
    request = {'type': 's', 't': 1, 'model': 'source', 'in': 64, 'out': 2, 'hash_ids': [1]}
    row = {'id': 'root-a', 'block_size': 64, 'hash_id_scope': 'local', 'requests': [
        request, {'type': 'subagent', 't': 2, 'agent_id': 'child', 'requests': [{**request, 't': 2}]},
    ]}
    first = list(plugin.normalize_record(row, 0))
    second = list(plugin.normalize_record({**row, 'id': 'root-b'}, 1))
    assert first[0].request == first[1].request
    assert first[0].request != second[0].request
    assert first[0].session_id != first[1].session_id
    assert first[1].metadata['source_branch_id'] == 'main/child'
    assert second[0].created_at is not None and first[0].created_at is not None
    assert second[0].created_at.timestamp() - first[0].created_at.timestamp() == 2
    with pytest.raises(ValueError, match='duplicate'):
        list(plugin.normalize_record(row, 2))
