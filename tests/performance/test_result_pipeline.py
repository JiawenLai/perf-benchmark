from benchmarks.result_pipeline import replay


async def test_fixed_fact_replay_preserves_all_results_across_batch_boundaries():
    result = await replay(127)
    assert result["facts"] == 127 * 9
    assert result["persisted"] == {"turns": 127, "attempts": 127, "sessions": 127}
    assert result["http_capacity_claim"] is False
