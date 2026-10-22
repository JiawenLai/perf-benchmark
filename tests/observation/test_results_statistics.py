"""Statistics views preserve persisted windows, supported cells and units over real HTTP/SQLite."""

from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import MetricWindowMeasurement
from perf_benchmark.pipeline.contracts.results import MetricPoint
from tests.observation.test_results_service import BASE, MONO, store as store


async def test_statistics_windows_means_and_time_range_are_independent(store):
    root, _, sink, run, trial = store
    trial.measurements.metric_windows = (
        MetricWindowMeasurement("overall", MONO, MONO + 120_000_000_000, 120, "available", None),
        MetricWindowMeasurement("last30s", MONO + 90_000_000_000, MONO + 120_000_000_000, 30, "available", None),
        MetricWindowMeasurement("steady_occupancy", None, None, None, "unavailable", "unbounded_by_scheduler"),
    )
    await sink.write_trial(trial)
    points = []
    for window, value in (("overall", 20.), ("last30s", 10.), ("steady_occupancy", None)):
        for metric, stat, unit in (("tpot", "am", "ms"), ("tpot", "twm", "ms"), ("tpot", "tm", "ms"),
                                   ("tpot", "p90", "ms"), ("workload_total", "value", "tok/s")):
            points.append(MetricPoint("trial", trial.id, window, metric, stat, value, unit,
                                      "fixture", "available" if value is not None else "unavailable",
                                      None if value is not None else "unbounded_by_scheduler", "transport"))
    await sink.write_metric_points(points)
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/statistics?trial={trial.id}"
        full = await (await client.get(url + "&view=distribution&window=last30s&from=1&to=2")).json()
        row = full["items"][0]
        assert row["metric"] == "tpot" and row["am"] == "10" and row["unit"] == "ms"
        assert "twm" not in row and "hm" not in row and "tm" not in row
        assert full["time_range_applied"] is False
        means = await (await client.get(url + "&view=means&window=last30s")).json()
        assert means["items"][0]["hm"] == "不适用"
        assert means["items"][0]["twm"] == "10"
        failed = await (await client.get(url + "&view=means&window=steady_occupancy")).json()
        assert failed["items"][0]["hm"] == "不适用"
        assert failed["items"][0]["am"] == "不可用：unbounded_by_scheduler"
        comparison = await (await client.get(url + "&view=compare&statistic=p90")).json()
        rows = {r["metric"]: r for r in comparison["items"]}
        assert rows["tpot"]["overall"] == "20" and rows["tpot"]["last30s"] == "10"
        assert rows["workload_total"]["statistic"] == "value"
        assert rows["tpot"]["steady_occupancy"] == "不可用：unbounded_by_scheduler"
        windows = await (await client.get(f"/api/runs/{run.id}/windows")).json()
        assert windows["items"][0]["start_ns"] == str(MONO)
        assert windows["items"][0]["start_ms"] == BASE
        missing = await (await client.get(url + "&window=missing")).json()
        assert missing["items"] == [] and missing["summary"][0]["data_state"] == "not_recorded"
        assert missing["state"] == "in_progress"
        assert (await client.get(url + "&window=timeline:0")).status == 400
        assert (await client.get(url + "&view=missing")).status == 400
        assert (await client.get(url + "&statistic=missing")).status == 400


async def test_group_table_exposes_only_persisted_statistics_and_preserves_navigation(store):
    root, _, _, run, _ = store
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/statistics?view=groups")).json()
        row = data["items"][0]
        assert row["total"] == row["eligible"] == row["valid"] == 41
        assert row["p99"] == "0.765" and "p90" not in row
        assert row["dimensions"] == "input_tokens"
        assert row["group"] == "0-255"
        empty = await (await client.get(f"/api/runs/{run.id}/statistics?view=groups&dimension=cache")).json()
        assert empty["items"] == []
        data = await (await client.get(f"/api/runs/{run.id}/requests?offset=50")).json()
        assert "var-request_offset=50" in data["items"][0]["detail_url"]


async def test_repetition_suffixes_and_statistic_units_are_not_mixed(store):
    from perf_benchmark.pipeline.contracts.facts import ComparisonPoint, RepetitionPlan
    from tests.saver.test_sqlite import _trial_fact

    root, _, sink, run, trial = store
    trial.status = "succeeded"
    await sink.write_trial(trial, _trial_fact(trial, comparison=ComparisonPoint("c2", "concurrency", 2, "requests"),
                                              repetition=RepetitionPlan(1, 3)))
    await sink.write_metric_points(tuple(
        MetricPoint("comparison", "c2", "overall", "ttft", stat, value, unit, "fixture", "available", None, "metrics")
        for stat, value, unit in (("p90_median", .4, "s"), ("p90_cv", .2, "ratio"),
                                  ("p90_trimmed_mean_10pct", .42, "s"), ("p90_bootstrap_median_ci_lower", .3, "s"),
                                  ("p90_bootstrap_median_ci_upper", .5, "s"))
    ))
    await sink.flush()
    async with TestClient(TestServer(create_app(root))) as client:
        data = await (await client.get(f"/api/runs/{run.id}/statistics?view=repetitions")).json()
        assert len(data["items"]) == 1
        row = data["items"][0]
        assert row["statistic"] == "p90" and row["unit"] == "s"
        assert row["cv"] == "0.2" and row["median"] == "0.4"
        assert row["bootstrap_median_ci_lower"] == "0.3"
        assert row["trimmed_mean_10pct"] == "0.42"


async def test_terminal_trial_does_not_publish_final_table_before_run_finalization(store):
    root, _, sink, run, trial = store
    trial.status = "succeeded"
    await sink.write_trial(trial)
    await sink.flush()  # A terminal Trial can be committed before the final points.
    async with TestClient(TestServer(create_app(root))) as client:
        url = f"/api/runs/{run.id}/"
        for operation in ("statistics", "metrics"):
            data = await (await client.get(url + operation)).json()
            assert data["state"] == "in_progress"
            assert data["summary"][0]["label"] == "未最终确定"
        value = .12345678901234567
        await sink.write_metric_points((
            MetricPoint("trial", trial.id, "overall", "ttft", "p99", value, "s", "fixture",
                        "available", None, "transport"),
        ))
        await sink.flush()
        still_running = await (await client.get(url + "statistics")).json()
        assert still_running["state"] == "in_progress"
        run.status = "succeeded"
        await sink.finalize(run)
        final = await (await client.get(url + "statistics?from=1&to=2")).json()
        assert final["state"] == "final" and final["summary"][0]["label"] == "最终结果"
        assert final["time_range_applied"] is False
        row = next(row for row in final["items"] if row["metric"] == "ttft")
        raw = await (await client.get(url + "metrics")).json()
        assert raw["state"] == "final"
        assert float(row["p99"]) == value and row["unit"] == "s"
        assert row["p99"] == str(value)  # No six-significant-digit truncation.
        assert any(item["value"] == value and item["state"] == "final" for item in raw["items"])


async def test_failed_and_cancelled_runs_expose_retained_results_as_partial(store):
    root, _, sink, run, trial = store
    trial.status = "succeeded"
    await sink.write_trial(trial)
    async with TestClient(TestServer(create_app(root))) as client:
        for status in ("failed", "cancelled"):
            run.status = status
            await sink.finalize(run)
            for operation in ("statistics", "metrics"):
                data = await (await client.get(f"/api/runs/{run.id}/{operation}")).json()
                assert data["items"]  # Preserve the committed values.
                assert data["state"] == "partial"
                assert data["summary"][0]["run_status"] == status
                assert data["summary"][0]["label"] == "保留结果"
            empty = await (await client.get(f"/api/runs/{run.id}/statistics?search=absent")).json()
            assert empty["items"] == [] and empty["state"] == "partial"
            assert empty["summary"][0]["data_state"] == "not_recorded"
