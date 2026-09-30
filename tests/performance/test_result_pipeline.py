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
    assert result["facts"] == 127 * 11
    assert result["persisted"] == {"turns": 127, "attempts": 127, "sessions": 127}
    assert result["http_capacity_claim"] is False


def test_replay_fixture_uses_real_time_scale_and_balanced_occupancy():
    from benchmarks.result_pipeline import facts
    from perf_benchmark.pipeline.results.measurement import TurnFact, OccupancyFact
    rows = list(facts(1002))
    turn = next(r for r in rows if type(r) is TurnFact)
    assert turn.response_completed_ns - turn.request_ns == 200_000_000
    assert turn.response_samples[0][1] - turn.request_ns == 50_000_000
    active = [r.value for r in rows if isinstance(r, OccupancyFact) and r.kind == "in_flight"]
    assert max(active) == 1000
    assert active[-1] == 0


def test_replay_includes_initial_sessions_and_randomly_distributed_stable_ids():
    from benchmarks.result_pipeline import events
    from perf_benchmark.core.models import Session
    from perf_benchmark.pipeline.results.measurement import TurnFact
    rows = list(events(32))
    sessions = [item for item in rows if isinstance(item, Session)]
    ids = [item.id for item in sessions]
    assert len(set(ids)) == 32
    assert ids != sorted(ids)
    assert all(len(item.removeprefix("session-")) == 12 for item in ids)
    assert ids == [item.id for item in events(32) if isinstance(item, Session)]
    turns = {item.session_id: item.id for item in rows if type(item) is TurnFact}
    assert all(len(item.turns) == 1 and item.turns[0].id == turns[item.id] for item in sessions)


def test_full_schema_storage_probe_conserves_records():
    from benchmarks.result_storage import measure
    result = measure(127, 100)
    assert result["persisted"] == {"turns": 127, "attempts": 127, "sessions": 127}
    assert result["records"] >= 127 * 4
    assert result["http_capacity_claim"] is False


def test_prepared_replay_identity_preserves_parent_links():
    from benchmarks.result_pipeline import request_events
    for ordinal in (0, 10, 1000):
        _, _, turn, session = request_events(ordinal, "prepared")
        assert session.id == f"trial:session-{ordinal}"
        assert turn.id == f"trial:turn-{ordinal}-0"
        assert turn.session_id == session.id


def test_streaming_storage_probe_finishes_aggregation_and_exports_summary():
    from benchmarks.result_storage import measure
    result = measure(10, 100, streaming=True)
    assert result['persisted'] == {'turns': 10, 'attempts': 10, 'sessions': 10}
    assert result['diagnostics']['request_fact_mismatches'] == 0
    assert result['diagnostics']['metrics_temporary_removed']
    assert result['diagnostics']['html_bytes'] > 0
    assert result['diagnostics']['metrics_finalization_seconds'] > 0
    assert result['http_capacity_claim'] is False
