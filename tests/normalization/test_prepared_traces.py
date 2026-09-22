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
    row = {"artifact_version": 1, "trace_source": source, "session_id": "one", "turn_id": "one:0",
           "turn_order_key": 0, "created_at": "2024-05-10T00:00:00+00:00", "input_kind": "completion",
           "request_json": '{"prompt":"sample text"}', "input_tokens": 3, "output_tokens": 2,
           "source_session_id": None, "metadata_json": json.dumps(extra), "causal_json": None}
    draft = list(plugin.normalize_record(row, 0))[0]
    assert draft.request == {"prompt": "sample text"}
    assert draft.requested_output_tokens == 2
    with pytest.raises(ValueError, match="prepared trace artifact"):
        list(plugin.normalize_record({**row, "trace_source": "wrong"}, 0))
    with pytest.raises(ValueError):
        list(plugin.normalize_record({**row, "input_tokens": 0}, 0))


def test_prepared_mm_image_chat_request_keeps_target_separate_from_processor_count():
    spec = create_registry().resolve("normalization", "servegen")
    plugin = spec.factory(spec.settings_parser({}))
    row = {"artifact_version": 1, "trace_source": "servegen", "session_id": "one", "turn_id": "one:0",
           "turn_order_key": 0, "created_at": "2024-05-10T00:00:00+00:00", "input_kind": "chat",
           "request_json": json.dumps({"messages": [{"role": "user", "content": [
               {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]}]}),
           "input_tokens": 128, "output_tokens": 2, "source_session_id": None,
           "metadata_json": json.dumps({"content_kind": "statistically_synthetic",
                                        "target_image_tokens": [128], "processor_image_tokens": [121]}), "causal_json": None}
    draft = list(plugin.normalize_record(row, 0))[0]
    assert draft.metadata["target_image_tokens"] == [128]
    assert draft.metadata["processor_image_tokens"] == [121]
