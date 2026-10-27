import json

import pytest

from perf_benchmark.plugins import create_registry


@pytest.mark.parametrize("source,extra", [
    ("qwen-bailian", {"source_block_size": 16}),
    ("mooncake", {"source_block_size": 512}),
    ("burstgpt", {"source_schema": "v2"}),
    ("azure-2024", {"source_time_basis": "utc"}),
    ("servegen", {"content_kind": "statistically_synthetic"}),
    ("agentx", {"source_block_size": 64, "hash_id_scope": "local"}),
])
def test_each_source_accepts_only_its_prepared_artifact(source, extra):
    spec = create_registry().resolve("normalization", source)
    plugin = spec.factory(spec.settings_parser({}))
    version = 3 if source == "agentx" else 2
    request = {"messages": [{"role": "user", "content": "sample text"}]} if source == "agentx" else {"prompt": "sample text"}
    if source == "agentx":
        extra = {**extra, "source_input_tokens": 2, "input_token_count_method": "local_chat_template"}
    row = {"artifact_version": version, "trace_source": source, "session_id": "one", "turn_id": "one:0",
           "turn_order_key": 0, "created_at": "2024-05-10T00:00:00+00:00", "input_kind": "chat" if source == "agentx" else "completion",
           "request_json": json.dumps(request), "input_tokens": 3,
           "source_output_tokens": 2, "requested_output_tokens": 2,
           "source_session_id": None, "metadata_json": json.dumps(extra), "causal_json": None}
    draft = list(plugin.normalize_record(row, 0))[0]
    assert draft.request == request
    assert draft.requested_output_tokens == 2
    with pytest.raises(ValueError, match="prepared trace artifact"):
        list(plugin.normalize_record({**row, "trace_source": "wrong"}, 0))
    with pytest.raises(ValueError, match=f"version {version} prepared trace artifact"):
        list(plugin.normalize_record({**row, "artifact_version": version - 1}, 0))
    with pytest.raises(ValueError):
        list(plugin.normalize_record({**row, "input_tokens": 0}, 0))


def test_prepared_mm_image_chat_request_keeps_target_separate_from_processor_count():
    spec = create_registry().resolve("normalization", "servegen")
    plugin = spec.factory(spec.settings_parser({}))
    row = {"artifact_version": 2, "trace_source": "servegen", "session_id": "one", "turn_id": "one:0",
           "turn_order_key": 0, "created_at": "2024-05-10T00:00:00+00:00", "input_kind": "chat",
           "request_json": json.dumps({"messages": [{"role": "user", "content": [
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]}]}),
           "input_tokens": 128, "source_output_tokens": 2, "requested_output_tokens": 2, "source_session_id": None,
           "metadata_json": json.dumps({"content_kind": "statistically_synthetic",
                                        "target_image_tokens": [128], "processor_image_tokens": [121]}), "causal_json": None}
    draft = list(plugin.normalize_record(row, 0))[0]
    assert draft.metadata["target_image_tokens"] == [128]
    assert draft.metadata["processor_image_tokens"] == [121]


@pytest.mark.parametrize("source_output,requested,reason", [
    (0, 1, None), (0, 2, "agentx_min_output_tokens"),
    (0, 0, "agentx_min_output_tokens"), (-1, 1, "agentx_min_output_tokens"),
    (2, 1, "agentx_min_output_tokens"), (2, 2, "agentx_min_output_tokens"),
])
def test_prepared_output_adjustment_must_preserve_its_explicit_source_policy(source_output, requested, reason):
    spec = create_registry().resolve("normalization", "agentx")
    plugin = spec.factory(spec.settings_parser({}))
    row = {"artifact_version": 3, "trace_source": "agentx", "session_id": "one", "turn_id": "one:0",
           "turn_order_key": 0, "created_at": "2024-05-10T00:00:00+00:00", "input_kind": "chat",
           "request_json": '{"messages":[{"role":"user","content":"sample text"}]}', "input_tokens": 3,
           "source_output_tokens": source_output, "requested_output_tokens": requested,
           "source_session_id": None, "metadata_json": json.dumps({
               "source_block_size": 64, "hash_id_scope": "local", "adjustment_reason": reason,
               "source_input_tokens": 2, "input_token_count_method": "local_chat_template",
           }), "causal_json": None}
    with pytest.raises(ValueError):
        list(plugin.normalize_record(row, 0))


@pytest.mark.parametrize("kind,source_count,method", [
    ("completion", 64, "local_chat_template"),
    ("chat", None, "local_chat_template"),
    ("chat", 0, "local_chat_template"),
    ("chat", True, "local_chat_template"),
    ("chat", 64, "source_length"),
])
def test_agentx_v3_rejects_missing_chat_or_count_provenance(kind, source_count, method):
    from perf_benchmark.pipeline.preparation.prepared_trace import prepared_turn

    row = {"artifact_version": 3, "trace_source": "agentx", "input_kind": kind,
           "request_json": '{"messages":[{"role":"user","content":"sample"}]}',
           "input_tokens": 67, "source_output_tokens": 2, "requested_output_tokens": 2,
           "metadata_json": json.dumps({"source_input_tokens": source_count,
                                        "input_token_count_method": method})}
    with pytest.raises(ValueError, match="Chat snapshot with source and local template counts"):
        prepared_turn(row, "agentx")
