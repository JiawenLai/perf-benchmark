import json
import re
from threading import current_thread, main_thread
from dataclasses import asdict
from typing import cast

from perf_benchmark.pipeline.contracts.results import RequestSnapshot

from perf_benchmark.core.models import RequestMeasurements

import pytest

from perf_benchmark.pipeline.contracts import (
    RunRecord,
)
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings


class PagedReader:
    location = "/tmp/results.db"

    def measurements(self, run_id, **kwargs):
        return {}

    def trials(self, run_id):
        return ()

    def sweep_records(self, run_id):
        return ()

    def summary(self, run_id):
        assert current_thread() is not main_thread()
        return {"name": "<script>alert(1)</script>", "status": "succeeded"}

    def read_updates(self, *args, **kwargs):
        raise AssertionError('summary export must not scan request changes')

    def iter_summary_records(self, run_id):
        from perf_benchmark.pipeline.contracts.results import MetricPoint
        assert current_thread() is not main_thread()
        yield RunRecord("r", "safe", "succeeded", "", None, "", "", "PRIVATE_ERROR", {})
        yield MetricPoint('trial', 't', 'total', 'tpot', 'am', None,
                          'ms', 'test-v1', 'unavailable', 'non_streaming_response', None)
        for index in range(1201):
            yield MetricPoint('trial', 't', f'timeline:{index}', 'e2e', 'am', .1,
                              's', 'test-v1', 'available', None, 'client')


async def test_html_streams_summaries_without_request_scan_and_escapes_scripts(tmp_path, stage_context):
    path = tmp_path / "result.html"
    result = await HtmlExporter(parse_settings({"output": str(path)})).export(
        "r", PagedReader(), stage_context("exporter")
    )
    assert result.outputs[0].location == str(path)
    output = path.read_text()
    pages = re.findall(
        r'<script type="application/json" class="result-page">(.*?)</script>', output
    )
    records = [row for page in pages for row in json.loads(page)]
    assert len(pages) == 3 and len(records) == 1203
    assert records[-1]["window"] == "timeline:1200"
    assert not any(r["kind"] in {"turn", "attempt"} for r in records)
    assert "perf-benchmark results serve" in output
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in output
    assert all(
        secret not in output
        for secret in ["PRIVATE_ERROR", "PRIVATE_BODY", "PRIVATE_AUTH", "PRIVATE_USAGE"]
    )
    assert "<script src=" not in output and "fetch(" not in output
    unavailable = next(row for row in records if row.get("metric") == "tpot")
    assert unavailable["value"] is None
    assert unavailable["availability"] == "unavailable"
    assert unavailable["unavailable_reason"] == "non_streaming_response"
    assert 'id="measurement-semantics"' in output
    assert "ITL 是这些事件的相邻接收间隔" in output
    assert "TPOT 的 token 分母来自服务端 usage" in output
    assert "有效 / 预期样本" in output
    assert "成功 / 失败请求的统计资格" in output
    assert "overall 保存全程事实" in output
    assert "目标保持 hold" in output
    assert "Effective 与 Active 是同一条阶段阶梯函数的两个分母" in output
    assert "credit_clock_not_observed" in output
    assert "2026-10-18 的 vLLM main 把 E2EL 停在最后一个 choices 帧" in output
    assert "steady_occupancy" in output
    assert "5 × 目标并发" in output
    assert "constant@x" in output
    assert "峰值吞吐点与 SLO 达标点是两个字段" in output
    assert "本次 Run 没有容量搜索记录" in output
    assert 'id="pareto"' in output
    assert "本次 Run 没有已完成的 sweep.values，因此没有 Pareto。" in output
    assert "workload_completion" in output and "decode_throughput" in output


async def test_html_renders_cache_warmup_in_trial_evidence_table(tmp_path, stage_context):
    class WarmupReader(PagedReader):
        def trials(self, run_id):
            return ({"trial_id": "t", "status": "failed", "metadata": {"preparation": {"cache_warmup": {
                "source": "first_turns", "status": "not_started", "target_scope": "initial_cycle_0",
                "selected_sessions": None, "planned_requests": None, "attempted_requests": 0,
                "succeeded_requests": 0, "backend_verification": "unverified",
            }}}},)

    path = tmp_path / "result.html"
    await HtmlExporter(parse_settings({"output": str(path)})).export("r", WarmupReader(), stage_context("exporter"))
    table = path.read_text().split("<h3>Trial 资格与压力</h3>", 1)[1].split("</table>", 1)[0]
    assert "缓存预热" in table
    assert "first_turns" in table and "not_started" in table
    assert "initial_cycle_0" in table and "后端未验证" in table
    assert "成功 0 / 尝试 0 / 计划 未知" in table


@pytest.mark.parametrize(
    "url",
    ["javascript:alert(1)", "https://user:password@example.com", "https://host/?token=secret"],
)
def test_report_rejects_unsafe_external_urls(url):
    with pytest.raises(ValueError):
        parse_settings({"grafana_url": url})


@pytest.mark.parametrize("suffix", ["", "-wal", "-shm"])
async def test_report_preserves_database_and_sidecars(tmp_path, stage_context, suffix):
    database = tmp_path / "results.db"
    target = tmp_path / ("results.db" + suffix)
    target.write_bytes(b"existing-result-file")
    reader = PagedReader()
    reader.location = str(database)
    exporter = HtmlExporter(parse_settings({"output": str(target)}))
    with pytest.raises(ValueError, match="must not replace"):
        await exporter.export("r", reader, stage_context("exporter"))
    assert target.read_bytes() == b"existing-result-file"


async def test_html_renders_peak_and_compliance_as_separate_rows(tmp_path, stage_context):
    from perf_benchmark.pipeline.contracts.sweep import SweepRecord, TrialValidity

    def measured(sequence, status, value, trial_id, lower, upper=None):
        return SweepRecord(
            "r", sequence, "request_rate", "probe", status, value=value,
            trial_ids=(trial_id,), lower=lower, upper=upper,
            validity=(TrialValidity(trial_id, "succeeded", "pass"),),
        )

    class CapacityReader(PagedReader):
        def trials(self, run_id):
            def trial(trial_id, rate):
                return {
                    "trial_id": trial_id,
                    "status": "succeeded",
                    "execution_status": "succeeded",
                    "metadata": {},
                    "load_profile": {
                        "mode": "open-loop",
                        "target_request_rate": rate,
                        "arrival_distribution": "constant",
                    },
                    "scheduling": {},
                    "validity": {"status": "pass", "reasons": [], "observations": []},
                }
            return (trial("compliance", 3.5), trial("peak", 16))

        def sweep_records(self, run_id):
            return (
                measured(1, "pass", 3.5, "compliance", 3.5),
                measured(2, "fail", 16, "peak", 3.5, 16),
                SweepRecord(
                    "r", 3, "request_rate", "finished", "boundary_confirmed",
                    lower=3.5, upper=16, reason="boundary_confirmed",
                ),
            )

        def metric_points(self, run_id, *, scope, scope_id, window, names=None):
            values = {"compliance": 3.2, "peak": 13.0}
            value = values.get(scope_id)
            if value is None:
                return {}
            return {"workload_rps": {
                "unit": "req/s",
                "formula_version": "test",
                "availability": "available",
                "unavailable_reason": None,
                "source": "test",
                "statistics": {"value": value},
                "statistic_metadata": {"value": {"availability": "available"}},
            }}

    path = tmp_path / "capacity.html"
    await HtmlExporter(parse_settings({"output": str(path)})).export(
        "r", CapacityReader(), stage_context("exporter"),
    )
    output = path.read_text()
    peak = output.index("<td>峰值吞吐点</td>")
    compliance = output.index("<td>SLO 达标点</td>")
    assert peak != compliance
    peak_row = output[peak:output.index("</tr>", peak)]
    compliance_row = output[compliance:output.index("</tr>", compliance)]
    assert "constant@16" in peak_row and "13 req/s" in peak_row
    assert "constant@3.5" in compliance_row and "3.2 req/s" in compliance_row
    assert "13 req/s" not in compliance_row
    assert "constant@3.5" not in peak_row
    assert "到达 rps（constant@x）" in output
    assert "完成 rps（GuideLLM Req）" in output


def test_summary_projection_excludes_attempt_details():
    from perf_benchmark.pipeline.contracts import AttemptResultRecord
    from perf_benchmark.plugins.exporter.html.render import projection

    started = 10**18 + 1
    record = AttemptResultRecord(
        turn_id="t",
        session_id="s",
        attempt=1,
        status="cancelled",
        error="PRIVATE_ERROR",
        error_origin="scenario",
        measurements=cast(RequestSnapshot, asdict(RequestMeasurements())),
        usage={},
        metrics={},
        scenario_passed=True,
        trigger_ns=started,
        decision_ns=started + 1,
        applied_ns=started + 2,
        plan={"private": "PRIVATE_PLAN"},
    )
    value = projection(record, "trial")
    assert value is None
