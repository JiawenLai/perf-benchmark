import pytest

from benchmarks.result_pipeline import replay
from perf_benchmark.plugins.saver import sqlite


@pytest.mark.parametrize("profile", [False, True])
async def test_fixed_fact_replay_preserves_all_results_across_batch_boundaries(profile):
    encode = sqlite._encode_row
    result = await replay(127, profile=profile)
    assert sqlite._encode_row is encode
    if profile:
        assert result["diagnostics"]["encoding"]["calls"] >= 127 * 3
        assert result["diagnostics"]["sql_calls"]["transaction_exit"] > 0
    assert result["facts"] == 127 * 9
    assert result["persisted"] == {"turns": 127, "attempts": 127, "sessions": 127}
    assert result["http_capacity_claim"] is False
