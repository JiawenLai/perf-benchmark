"""Every catalog metric has a configurable formal Results API query path."""

import asyncio
import json
import re
from dataclasses import replace
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app.results import create_app
from perf_benchmark.core.models import Trial
from perf_benchmark.pipeline.contracts.facts import (
    LoadProfile, RampHoldPlan, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.results.measurement import OccupancyFact
from perf_benchmark.plugins.metrics.standard.backend import StandardMetricsBackend
from perf_benchmark.plugins.metrics.standard.catalog import METRIC_CATALOG
from perf_benchmark.plugins.metrics.standard.windows import WINDOW_ORDER
from tests.metrics.test_groups import fact as turn_fact
from tests.observation.test_results_service import BASE, MONO, iso, store as store


def _panels(items):
    for item in items:
        yield item
        yield from _panels(item.get("panels", ()))


def test_inference_memory_is_scoped_to_the_selected_run_host_and_individual_workers():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panels = {panel["title"]: panel for panel in _panels(dashboard["panels"])}
    host = panels["推理宿主机内存"]
    workers = panels["vLLM worker 进程 RSS"]
    for panel in (host, workers):
        assert panel["datasource"]["uid"] == "prometheus"
        assert panel["fieldConfig"]["defaults"]["unit"] == "bytes"
        assert not panel["fieldConfig"]["defaults"]["custom"]["spanNulls"]
        for target in panel["targets"]:
            expr = target["expr"].replace("${instance}", "selected")
            for selector in re.findall(r"\{([^{}]+)\}", expr):
                assert all(label in selector for label in (
                    'benchmark_run_id="$run"', 'observer_replay="0"', 'job="inference"',
                    'instance=~"selected"',
                ))
            assert "vector(0)" not in expr and "sum(" not in expr
            assert "{{instance}}" in target["legendFormat"]

    total, available, used = [target["expr"] for target in host["targets"]]
    assert total.startswith("node_memory_MemTotal_bytes{")
    assert available.startswith("node_memory_MemAvailable_bytes{")
    assert used == f"{total} - {available}"
    [rss] = workers["targets"]
    assert rss["expr"].startswith("namedprocess_namegroup_memory_bytes{")
    assert 'memtype="resident"' in rss["expr"] and "{{groupname}}" in rss["legendFormat"]
    assert "and ignoring (memtype)" in rss["expr"] and "namedprocess_namegroup_num_procs{" in rss["expr"]
    assert "== 1" in rss["expr"] and rss["expr"].count('groupname=~"vllm-worker:[0-9]+:.+"') == 2


def test_pod_restarts_show_the_sampled_count_for_each_container_in_the_run():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panels = {panel["title"]: panel for panel in _panels(dashboard["panels"])}
    panel = panels["Pod 重启次数"]
    [target] = panel["targets"]

    assert panel["type"] == "timeseries" and panel["datasource"]["uid"] == "prometheus"
    assert target["range"]
    assert target["expr"] == (
        'kube_pod_container_status_restarts_total{benchmark_run_id="$run",observer_replay="0",'
        'job="inference",instance!="",instance=~"${instance}",namespace!="",pod!="",container!=""}'
    )
    for label in ("namespace", "pod", "container", "uid", "instance"):
        assert "{{" + label + "}}" in target["legendFormat"]
    defaults = panel["fieldConfig"]["defaults"]
    assert defaults["decimals"] == 0 and defaults["min"] == 0
    assert not defaults["custom"]["spanNulls"]
    assert "lastNotNull" in panel["options"]["legend"]["calcs"]


def test_kv_offload_panels_keep_storage_scope_units_and_missing_data():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    row = next(panel for panel in dashboard["panels"] if "KV 卸载" in panel["title"])
    targets = {}
    for panel in row["panels"]:
        for target in panel["targets"]:
            expr = target["expr"]
            selectors = re.findall(r"\{([^{}]*)\}", expr.replace("${instance}", "selected"))
            assert selectors
            for selector in selectors:
                assert 'benchmark_run_id="$run"' in selector and 'observer_replay="0"' in selector
                assert 'job="inference"' in selector and 'instance=~"selected"' in selector
            assert "vector(0)" not in expr and "sum(" not in expr
            for metric in re.findall(r"([a-z][a-z0-9_:]+)\{benchmark_run_id", expr):
                targets.setdefault(metric, []).append((panel, expr))

    def unit(metric):
        panel, _ = targets[metric][0]
        return panel["fieldConfig"]["defaults"]["unit"]

    for metric in ("lmcache:local_cache_usage", "lmcache_mp_l1_memory_usage_bytes",
                   "master_allocated_bytes", "ucm:yuanrong_dram_used_bytes"):
        assert unit(metric) == "bytes"
    mp_panel, _ = targets["lmcache_mp_l1_memory_usage_bytes"][0]
    mp_target = next(t for t in mp_panel["targets"] if "lmcache_mp_l1_memory_usage_bytes" in t["expr"])
    assert "{{l1_tag}}" in mp_target["legendFormat"] and "{{backend}}" in mp_target["legendFormat"]
    assert len({targets[name][0][0]["id"] for name in (
        "lmcache:local_cache_usage", "master_allocated_bytes", "ucm:yuanrong_dram_used_bytes",
    )}) == 3
    for metric in ("vllm:simple_kv_offload_used_blocks", "vllm:simple_kv_offload_pending_store_blocks",
                   "vllm:ascend_store_delayed_release_blocks"):
        assert unit(metric) == "short"
    for metric in ("vllm:nixl_bytes_transferred_sum", "vllm:mooncake_bytes_transferred_sum",
                   "vllm:kv_offload_store_bytes_total", "vllm:kv_offload_load_bytes_total"):
        panel, expr = targets[metric][0]
        assert expr.startswith("rate(") and panel["fieldConfig"]["defaults"]["unit"] == "Bps"
    assert unit("vllm:kv_offload_cpu_cache_usage_perc") == "percentunit"


def test_native_cpu_residency_uses_matching_primary_capacity_and_row_wise_bytes():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panel, target = next((p, t) for p in _panels(dashboard["panels"]) for t in p.get("targets", ())
                         if "vllm:kv_offload_config_info{" in t.get("expr", ""))
    expr = target["expr"]
    assert "vllm:kv_offload_cpu_cache_resident_perc{" in expr
    assert "vllm:kv_offload_cpu_cache_usage_perc{" not in expr
    assert 'tier=~"|0:primary"' in expr and 'cpu_kv_cache_size_bytes=~"[0-9]+"' in expr
    assert "group_left (cpu_kv_cache_size_bytes)" in expr
    assert "count without" in expr and "== 1" in expr
    config_labels = {"tier", "cpu_num_chunks", "cpu_blocks_per_chunk",
                     "cpu_kv_cache_size_tokens", "cpu_kv_cache_size_bytes"}
    for names in re.findall(r"(?:ignoring|without)\s*\(([^)]+)\)", expr):
        assert {name.strip() for name in names.split(",")} == config_labels
    assert target["format"] == "table"
    transforms = {step["id"]: step["options"] for step in panel["transformations"]}
    assert transforms["convertFieldType"]["conversions"] == [
        {"targetField": "cpu_kv_cache_size_bytes", "destinationType": "number"},
    ]
    calculation = transforms["calculateField"]
    assert calculation["mode"] == "binary"
    assert calculation["binary"] == {"left": "Value", "operator": "*", "right": "cpu_kv_cache_size_bytes"}


def test_formal_trends_show_all_published_metrics_and_supported_statistics():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    statistics = next(item for item in dashboard["templating"]["list"] if item["name"] == "statistics")
    assert statistics["current"]["value"] == ["am"]
    assert [option.rsplit(" : ", 1)[-1] for option in statistics["query"].split(",")] == [
        "am", "p50", "p90", "p95", "p99", "min", "max", "hm",
    ]
    assert statistics["multi"] and statistics["hide"] == 0
    scalar = {
        "workload_prompt", "workload_completion", "workload_total", "offered_rps", "admitted_rps",
        "completed_rps", "pre_output_concurrency", "output_concurrency", "actual_session_rate",
        "actual_in_flight_concurrency",
    }
    expected = scalar | {
        "ttft", "tpot", "e2e", "itl", "input_tokens", "output_tokens", "prefill_throughput",
        "decode_throughput", "output_tokens_per_event_estimate", "speculative_acceptance_proxy",
    }
    trends = [(panel, target) for panel in _panels(dashboard["panels"])
              if panel["type"] == "timeseries" for target in panel.get("targets", ())
              if target.get("url", "").endswith("/series")]
    queried = set()
    for panel, target in trends:
        assert panel["datasource"]["uid"] == "benchmark-results"
        params = {item["key"]: item["value"] for item in target["url_options"]["params"]}
        metric = params["metric"]
        queried.add(metric)
        assert params == {
            "trial": "${trial:raw}", "metric": metric,
            "statistics": "value" if metric in scalar else "${statistics:csv}",
            "from": "${__from}", "to": "${__to}",
        }
        defaults = panel["fieldConfig"]["defaults"]
        assert defaults["custom"]["spanNulls"] is False
        assert defaults["custom"]["showPoints"] == "auto"
        assert any(f"var-bucket_metric={metric}&" in link["url"] for link in defaults["links"])
        if metric.endswith("_tokens"):
            assert defaults["unit"] == "suffix:tokens"
            assert defaults["custom"]["axisLabel"] == "tokens / request"
            assert "缺少 usage" in panel["description"]
    assert queried == expected
    note = next(panel for panel in _panels(dashboard["panels"])
                if panel.get("title") == "运行中趋势与测试后结果")
    assert note["gridPos"]["y"] < min(panel["gridPos"]["y"] for panel, _ in trends)
    assert "回填" in note["options"]["content"] and "不能平均" in note["options"]["content"]
    assert "80,000" in note["options"]["content"] and "400" in note["options"]["content"]
    for panel in _panels(dashboard["panels"]):
        for target in panel.get("targets", ()):
            params = {p["key"]: p["value"] for p in target.get("url_options", {}).get("params", ())}
            if params.get("metric") == "${bucket_metric:raw}" and target.get("url", "").endswith("/series"):
                assert params["statistics"] == "${statistics:csv},value"


def test_server_histograms_query_mean_by_default_and_keep_percentiles_on_demand():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    assert "server_statistics" in variables
    statistics = variables["server_statistics"]
    expected = ["am", "p1", "p5", "p10", "p50", "p90", "p95", "p99"]
    assert statistics["current"]["value"] == ["am"]
    assert statistics["multi"] and statistics["hide"] == 0
    panels = [panel for panel in _panels(dashboard["panels"])
              if any("histogram_quantile(" in target.get("expr", "") for target in panel.get("targets", ()))]
    assert panels
    panels_by_id = {panel["id"]: panel for panel in dashboard["panels"]}
    assert panels_by_id[192]["collapsed"]
    assert [panel["id"] for panel in panels_by_id[192]["panels"]] == [193]
    for panel_id in (19, 20, 21, 23, 24):
        targets = panels_by_id[panel_id]["targets"]
        assert targets
        assert all(target["legendFormat"].startswith("mean · ") and
                   "histogram_quantile(" not in target["expr"] for target in targets)
    collapsed_ids = {panel["id"] for row in dashboard["panels"] if row.get("collapsed")
                     for panel in row["panels"]}
    assert all(panel["id"] in collapsed_ids for panel in panels)
    for panel in panels:
        filters = [item for item in panel["transformations"] if item["id"] == "filterFieldsByName"]
        template = filters[0]["options"]["include"]["pattern"]
        assert "${server_statistics:regex}" in template and "${statistics:regex}" not in template
        pattern = template.replace("${server_statistics:regex}", "(" + "|".join(expected) + ")")
        visible = [target for target in panel["targets"] if re.search(pattern, target["legendFormat"])]
        families = {}
        for target in visible:
            statistic, family = target["legendFormat"].split(" · ", 1)
            families.setdefault(family, set()).add(statistic)
            if statistic != "am":
                quantile = re.search(r"histogram_quantile\(\s*([.\d]+)\s*,", target["expr"])
                assert quantile and float(quantile[1]) == int(statistic[1:]) / 100
        assert families and all(values == set(expected) for values in families.values())
        labels = [target["legendFormat"].replace("{{model_name}}", "TimeModel")
                  for target in panel["targets"]]
        assert {label.split(" · ")[0] for label in labels if re.search(pattern, label)} == set(expected)
        assert re.search(pattern, "Time")
        assert all("$__rate_interval" in target["expr"] for target in visible)
        subset = template.replace("${server_statistics:regex}", "(am|p90)")
        assert {label.split(" · ")[0] for label in labels if re.search(subset, label)} == {"am", "p90"}
        assert "近似值" in panel["description"]


def test_formal_statistics_tables_show_every_queried_statistic_by_default():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    assert variables["mean_scope"]["current"]["value"] == "means_all"
    panel = next(panel for panel in _panels(dashboard["panels"]) if panel["id"] == 111)
    targets = {target["refId"]: {p["key"]: p["value"] for p in target["url_options"]["params"]}
               for target in panel["targets"]}
    columns = {item["field"]["source"]: [] for table in panel["options"]["tables"] for item in table["items"]}
    for table in panel["options"]["tables"]:
        for item in table["items"]:
            columns[item["field"]["source"]].append(item)
    expected = {
        "distribution_full": {"n", "am", "p50", "p90", "p95", "p99", "min", "max",
                              "eligible_n", "std", "p1", "p5", "p10"},
        "${mean_scope:raw}": {"am", "tm", "hm", "twm"},
        "scalar": {"value"},
    }
    for view, names in expected.items():
        source, = [source for source, params in targets.items() if params["view"] == view]
        assert names <= {item["field"]["name"] for item in columns[source] if item["enabled"]}


def test_multi_instance_and_gpu_selection_survives_dashboard_data_links():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    for name in ("instance", "gpu_instance", "gpu", "npu_instance", "npu_id"):
        assert variables[name]["multi"] and variables[name]["includeAll"]

    def urls(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "url" and isinstance(item, str):
                    yield item
                else:
                    yield from urls(item)
        elif isinstance(value, list):
            for item in value:
                yield from urls(item)

    links = [url for url in urls(dashboard) if "${gpu:queryparam}" in url]
    assert links
    assert all("${gpu_instance:queryparam}" in url for url in links)
    assert all("${npu_instance:queryparam}" in url and "${npu_id:queryparam}" in url for url in links)


def test_prometheus_variables_use_datasource_escaping_and_field_filters_use_regex():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panels = tuple(_panels(dashboard["panels"]))
    query_contexts = []
    for panel in panels:
        for target in panel.get("targets", ()):
            datasource = target.get("datasource", panel.get("datasource", {}))
            if datasource.get("type") == "prometheus" and "expr" in target:
                query_contexts.append((f"panel {panel['id']} {target['refId']}", target["expr"]))

    def strings(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, list):
            for item in value:
                yield from strings(item)

    for variable in dashboard["templating"]["list"]:
        if variable.get("datasource", {}).get("type") == "prometheus":
            for field in ("query", "definition"):
                query_contexts.extend((f"variable {variable['name']} {field}", text)
                                      for text in strings(variable.get(field)))

    # Browser acceptance with svc.a:8000 found that explicit :regex formatting
    # left one backslash in a quoted PromQL string: HTTP 400, unknown escape
    # U+002E. The Prometheus datasource must escape source/trial selections;
    # Grafana's field-name filters still need JavaScript regex formatting.
    reference = re.compile(
        r"\$(?:\{(?P<braced>instance|gpu_instance|gpu|trial)(?P<format>:[^}]*)?\}"
        r"|(?P<bare>instance|gpu_instance|gpu|trial)\b)"
    )
    seen = set()
    assert query_contexts
    for context, expression in query_contexts:
        for match in reference.finditer(expression):
            name = match["braced"] or match["bare"]
            assert match[0] == "${" + name + "}", (context, match[0])
            seen.add(name)
    assert seen == {"instance", "gpu_instance", "gpu", "trial"}

    statistic_filters = [text for panel in panels
                         for text in strings(panel.get("transformations", ()))
                         if "server_statistics" in text]
    assert statistic_filters
    assert all("${server_statistics:regex}" in text for text in statistic_filters)


def test_overview_has_no_removed_nsight_route_or_capture_variable():
    serialized = (Path(__file__).parents[2] / "deploy/observation/overview.json").read_text()
    assert "Nsight" not in serialized
    assert "/diagnostics" not in serialized
    assert "${capture" not in serialized
    assert not any(item["name"] == "capture" for item in json.loads(serialized)["templating"]["list"])


def test_overview_has_catalog_independent_formal_table():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    def panels(items):
        for item in items:
            yield item
            yield from panels(item.get("panels", ()))

    all_panels = tuple(panels(dashboard["panels"]))
    assert len({panel["id"] for panel in all_panels}) == len(all_panels)
    table = next(panel for panel in all_panels if panel.get("title") == "指标目录结果 · 数值、单位与可用性")
    target, = table["targets"]
    assert target["url"].endswith("/api/runs/${run:percentencode}/metrics")
    assert {p["key"]: p["value"] for p in target["url_options"]["params"]} == {
        "window": "${result_window:raw}"}
    assert {column["selector"] for column in target["columns"]} >= {
        "scope", "scope_id", "metric", "statistic", "value", "unit", "availability", "reason", "source", "state"}
    assert METRIC_CATALOG  # The table contains no fixed metric whitelist.


def test_overview_quality_tables_use_distinct_formal_routes_and_bounded_details():
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    panels = {panel["id"]: panel for panel in _panels(dashboard["panels"])}
    assert panels[194]["type"] == "row"
    summary = panels[195]["targets"][0]
    details = panels[196]["targets"][0]
    assert summary["url"].endswith("/response-quality")
    assert details["url"].endswith("/response-quality-details")
    assert {column["selector"] for column in summary["columns"]} >= {
        "expected_count", "recorded_count", "complete_count", "pass_count", "fail_count",
        "inconclusive_count", "not_applicable_count", "error_count", "missing_count",
        "unmatched_count", "reason_counts"}
    assert {column["selector"] for column in details["columns"]} >= {
        "attempt_no", "checker_id", "status", "complete", "matched", "reason_codes"}
    assert {item["key"]: item["value"] for item in details["url_options"]["params"]} == {
        "trial": "${trial:raw}", "page_size": "1000"}
    phase = panels[197]["targets"][0]
    assert phase["url"].endswith("/response-quality")
    assert phase["root_selector"] == "$"
    assert {column["selector"] for column in phase["columns"]} >= {
        "enabled", "phase", "quality_state.pending", "quality_state.errors"}


def test_access_table_tracks_catalog_statistics_and_units():
    document = (Path(__file__).parents[2] / "docs/grafana-metric-access.md").read_text()
    catalog = next(table for table in document.split("\n\n") if table.startswith("| 指标 | 支持统计项 | 正式单位 |"))
    entries = {}
    for line in catalog.splitlines()[2:]:
        cells = [cell.strip().strip("`") for cell in line.split("|")[1:-1]]
        entries[cells[0]] = (cells[1], cells[2])
    assert entries == {
        name: (", ".join(definition.statistics), definition.unit)
        for name, definition in METRIC_CATALOG.items()
    }


def _trial_reports(complete, unobserved):
    second = 1_000_000_000
    backend = StandardMetricsBackend({"steady": {"min_ratio": .95, "min_duration_s": 2.}}, seed=0)
    backend.open()
    try:
        turns = []
        for index, offset in enumerate((0, 7, 16, 22, 31, 42)):
            start = MONO + offset * second
            turns.append(replace(
                turn_fact(f"matrix-{index}", start=start, cached=2),
                trial_id=complete.id, offered_ns=start, admitted_ns=start, first_ns=start + second // 10,
                last_ns=start + second // 2, response_completed_ns=start + second,
            ))
        backend.consume((*turns, OccupancyFact(complete.id, "in_flight", MONO, 1),
                         OccupancyFact(complete.id, "in_flight", MONO + 43 * second, 0)))
        fixed_load = LoadProfile("fixture", target_concurrency=1, max_concurrency=1, load=RampHoldPlan(5, 35))
        complete_scheduling = TrialSchedulingFact(
            offering_started_ns=MONO, offering_stopped_ns=MONO + 40 * second, load_completed=True,
        )
        return (
            backend.finalize_trial(TrialFact(complete.id, "succeeded", fixed_load, ResourceLimits(1, 1, 1),
                                             None, RepetitionPlan(), complete_scheduling)),
            backend.finalize_trial(TrialFact(unobserved.id, "cancelled", LoadProfile("fixture"),
                                             ResourceLimits(1, 1, 1), None, RepetitionPlan(), TrialSchedulingFact())),
        )
    finally:
        backend.close()


async def test_formal_metric_matrix_preserves_every_catalog_statistic_and_window_state(store):
    root, _, sink, run, complete = store
    unobserved = Trial(id=f"{run.id}:unobserved", run_id=run.id, ordinal=1, status="running")
    await sink.write_trial(unobserved)
    await sink.flush()
    expected_keys = {(name, statistic) for name, definition in METRIC_CATALOG.items()
                     for statistic in definition.statistics}

    async with TestClient(TestServer(create_app(root))) as client:
        async def read(operation, trial, **params):
            response = await client.get(f"/api/runs/{run.id}/{operation}", params={"trial": trial.id, **params})
            assert response.status == 200, await response.text()
            return await response.json()

        assert (await read("windows", unobserved))["items"] == []
        for window in WINDOW_ORDER:
            waiting = await read("metrics", unobserved, window=window)
            assert waiting["state"] == "in_progress" and waiting["items"] == []
            waiting_table = await read("statistics", unobserved, window=window)
            assert waiting_table["summary"][0]["data_state"] == "not_recorded"

        reports = await asyncio.to_thread(_trial_reports, complete, unobserved)
        complete.status = "succeeded"
        unobserved.status = "cancelled"
        for trial, report in zip((complete, unobserved), reports, strict=True):
            trial.measurements.metric_windows = report.windows
            await sink.write_trial(trial)
            await sink.write_metric_points(report.points)
        assert (await read("metrics", complete, window="overall"))["state"] == "in_progress"
        run.status = "succeeded"
        run.finished_at = iso(BASE + 44_000)
        await sink.finalize(run)

        for trial, report in zip((complete, unobserved), reports, strict=True):
            windows = {row["window"]: row for row in (await read("windows", trial))["items"]}
            assert set(windows) == set(WINDOW_ORDER)
            for window in WINDOW_ORDER:
                expected = {(p.metric, p.statistic): p for p in report.points if p.window == window}
                assert set(expected) == expected_keys
                data = await read("metrics", trial, window=window)
                assert data["state"] == "final" and data["summary"][0]["label"] == "最终结果"
                rows = {(row["metric"], row["statistic"]): row for row in data["items"]}
                assert len(data["items"]) == len(rows) == len(expected)
                assert set(rows) == set(expected)
                for key, point in expected.items():
                    assert rows[key] == {
                        "scope": "trial", "scope_id": trial.id, "name": trial.name, "state": "final",
                        "metric": point.metric, "statistic": point.statistic, "value": point.value,
                        "unit": point.unit, "availability": point.availability, "reason": point.unavailable_reason,
                        "source": point.source, "formula_version": point.formula_version,
                    }
                if trial is complete:
                    assert windows[window]["availability"] == "available"
                    assert rows["ttft", "p99"]["value"] == .1
                    assert rows["workload_completion_per_gpu", "value"]["reason"] == "gpu_count_not_configured"
                else:
                    reason = "load_not_configured" if window == "hold" else "measurement_window_unavailable"
                    assert windows[window]["unavailable_reason"] == reason
                    assert all(row["availability"] == "unavailable" and row["reason"] == reason
                               and row["value"] is None for row in rows.values())


async def test_inspector_stats_query_committed_results_independently_of_dashboard_range(store):
    root, _, _, run, _ = store
    dashboard = json.loads((Path(__file__).parents[2] / "deploy/observation/overview.json").read_text())
    inspector = [p for p in _panels(dashboard["panels"]) if p.get("type") == "stat" and any(
        t.get("url", "").endswith("/inspection-summary") for t in p.get("targets", []))]
    assert len(inspector) == 3
    async with TestClient(TestServer(create_app(root))) as client:
        for p in inspector:
            target, = p["targets"]
            assert p["datasource"]["uid"] == target["datasource"]["uid"] == "benchmark-results"
            assert target["url_options"]["params"] == [{"key": "trial", "value": "${trial:raw}"}]
            url = target["url"].removeprefix("http://results:8088").replace("${run:percentencode}", run.id)
            response = await client.get(url, params={"trial": ".*"})
            assert response.status == 200
            row, = (await response.json())["items"]
            selector = target["columns"][0]["selector"]
            assert row[selector] == -2
            defaults = p["fieldConfig"]["defaults"]
            assert defaults["noValue"] == "数据不可用"
            mapping = defaults["mappings"][0]["options"]
            assert mapping["-2"]["text"] == "未启用"
        issues = next(p for p in inspector if p["title"] == "异常回复数（本次 Run 累计）")
        assert issues["fieldConfig"]["defaults"]["thresholds"]["steps"][-1] == {"color": "red", "value": 1}


async def test_inspector_stat_database_failure_has_unavailable_values(store, monkeypatch):
    import sqlite3
    from perf_benchmark.app.results.service import ResultsService

    root, _, _, run, _ = store
    def unreadable(*args):
        raise sqlite3.DatabaseError("unreadable result")
    monkeypatch.setattr(ResultsService, "query", unreadable)
    async with TestClient(TestServer(create_app(root))) as client:
        result = await client.get(f"/api/runs/{run.id}/inspection-summary")
        assert result.status == 200
        item, = (await result.json())["items"]
        assert item["availability"] == "unavailable"
        assert item["issue_count"] is None and item["auto_count"] is None
        assert [item[field] for field in ("issue_stat", "auto_stat", "review_stat")] == [-3, -3, -3]
