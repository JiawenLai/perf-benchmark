"""Deployment contracts and GPU command construction, without claiming real GPU validation."""

import json
import configparser
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from perf_benchmark.pipeline.contracts import ObservationSettings

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def test_toolbox_observer_is_reachable_from_the_single_platform_container():
    value = yaml.safe_load((DEPLOY / "benchmark/run.yaml").read_text())
    settings = ObservationSettings.parse(value["observation"])
    assert settings.host == "0.0.0.0" and settings.port == 0
    assert settings.advertise_host == "perf-benchmark"
    assert settings.otlp_endpoint == "http://observation:4318/v1/traces"
    assert value["pipeline"]["saver"]["settings"]["path"].startswith("/work/results/")
    benchmark = yaml.safe_load((DEPLOY / "benchmark/compose.yaml").read_text())
    observation = yaml.safe_load((DEPLOY / "observation/compose.yaml").read_text())
    assert set(benchmark["services"]) == {"benchmark", "results"}
    assert "ports" not in benchmark["services"]["benchmark"]
    assert benchmark["services"]["results"]["volumes"] == ["workspace:/work:ro"]
    assert "ports" not in benchmark["services"]["results"]
    assert benchmark["networks"] == observation["networks"]
    for service, folder in [(benchmark["services"]["benchmark"], DEPLOY / "benchmark"),
                            (observation["services"]["observation"], DEPLOY / "observation")]:
        mounts = [v for v in service["volumes"] if "/targets:" in v or v.startswith("./targets:")]
        assert len(mounts) == 1
        assert (folder / mounts[0].split(":")[0]).resolve() == DEPLOY / "observation/targets"


def test_platform_internal_ports_do_not_collide():
    configs = {name: yaml.safe_load((DEPLOY / f"observation/{name}.yaml").read_text())
               for name in ["tempo", "loki", "pyroscope"]}
    ports = [3000, 12345, 4317, 4318, 9999, 9090, 3200, 3100, 4040, 14317, 14318]
    ports += [v["server"]["grpc_listen_port"] for v in configs.values()]
    ports += [v["memberlist"]["bind_port"] for v in configs.values()]
    assert len(ports) == len(set(ports))
    grpc = configs["pyroscope"]["server"]["grpc_listen_port"]
    assert configs["pyroscope"]["metastore"]["address"] == f"127.0.0.1:{grpc}"
    assert configs["pyroscope"]["query_backend"]["address"] == f"127.0.0.1:{grpc}"


def test_diagnostic_backends_and_result_queries_share_seven_day_retention():
    from perf_benchmark.app.results.projections import DIAGNOSTIC_RETENTION_SECONDS

    configs = {name: yaml.safe_load((DEPLOY / f"observation/{name}.yaml").read_text())
               for name in ("tempo", "loki", "pyroscope")}
    supervisor = configparser.ConfigParser()
    supervisor.read(DEPLOY / "observation/supervisord.conf")
    assert "--storage.tsdb.retention.time=168h" in supervisor["program:prometheus"]["command"].split()
    assert configs["tempo"]["compactor"]["compaction"]["block_retention"] == "168h"
    assert configs["loki"]["limits_config"]["retention_period"] == "168h"
    assert configs["loki"]["compactor"]["retention_enabled"] is True
    # TSDB index period is a storage requirement, not the log retention period.
    assert configs["loki"]["schema_config"]["configs"][0]["index"]["period"] == "24h"
    assert configs["pyroscope"]["limits"]["retention_period"] == "168h"
    assert DIAGNOSTIC_RETENTION_SECONDS == 168 * 3600


@pytest.mark.parametrize("runtime", ["docker", "nerdctl"])
def test_gpu_launch_uses_selected_runtime_and_preserves_command_arguments(tmp_path, runtime):
    binary = tmp_path / runtime
    capture = tmp_path / "argv.jsonl"
    binary.write_text(f"#!{sys.executable}\nimport os,sys,json\n"
                      "with open(os.environ['ARGV_CAPTURE'],'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n")
    binary.chmod(0o755)
    curl = tmp_path / "curl"
    curl.write_text("#!/bin/sh\nprintf 'DCGM_FI_DEV_GPU_UTIL{gpu=\"0\"} 0\\n'\n")
    curl.chmod(0o755)
    models = tmp_path / "models with spaces"
    models.mkdir()
    reports = tmp_path / "reports with spaces"
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ARGV_CAPTURE": str(capture),
           "NERDCTL_NAMESPACE": "diagnostics", "DCGM_EXPORTER_IMAGE": "exporter:pinned",
           "GPU_BIND_IP": "192.0.2.10", "NSIGHT_IMAGE": "nsight:pinned",
           "BENCHMARK_RUN_ID": "run-123", "MODEL_DIR": str(models), "REPORT_DIR": str(reports),
           "GPU_DEVICES": "GPU-one,GPU-two"}
    subprocess.run(["bash", str(DEPLOY / "gpu/dcgm.sh"), runtime, "up"], env=env,
                   check=True, capture_output=True, text=True, timeout=10)
    command = ["vllm", "serve", "/models/path with spaces", "--port", "8000"]
    subprocess.run(["bash", str(DEPLOY / "gpu/nsight.sh"), runtime, "run", *command], env=env,
                   check=True, capture_output=True, text=True, timeout=10)
    dcgm, nsight = [json.loads(line) for line in capture.read_text().splitlines()]
    prefix = ["--namespace", "diagnostics"] if runtime == "nerdctl" else []
    assert dcgm[:len(prefix) + 1] == [*prefix, "run"]
    assert nsight[:len(prefix) + 1] == [*prefix, "run"]
    assert dcgm[dcgm.index("--cap-add") + 1] == "SYS_ADMIN"
    assert dcgm[dcgm.index("--gpus") + 1] == "all"
    assert nsight[nsight.index("--gpus") + 1] == '"device=GPU-one,GPU-two"'
    assert nsight[-len(command):] == command
    assert f"type=bind,src={models},dst=/models,readonly" in nsight
    assert f"type=bind,src={reports},dst=/reports" in nsight
    assert "--privileged" not in nsight and "--pid" not in nsight


def test_packaged_dashboard_controls_preserve_query_boundaries():
    dashboard = json.loads((DEPLOY / "observation/overview.json").read_text())

    def flatten(panels):
        for panel in panels:
            yield panel
            yield from flatten(panel.get("panels", ()))

    panels = {panel["id"]: panel for panel in flatten(dashboard["panels"])}
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    for panel_id, prefix in ((75, "request"), (81, "attempt")):
        panel = panels[panel_id]
        pagination = panel["options"]["tables"][0]["pagination"]
        assert pagination["mode"] == "query"
        assert variables[prefix + "_offset"]["type"] == "custom"
        assert variables[prefix + "_offset"]["options"][0]["value"] == "0"
        assert pagination["query"]["offsetVariable"] == prefix + "_offset"
        assert pagination["query"]["pageSizeVariable"] == prefix + "_size"
        assert {target["root_selector"] for target in panel["targets"]} == {"$.items", "$.pagination"}
        for target in panel["targets"]:
            params = {item["key"]: item["value"] for item in target["url_options"]["params"]}
            assert params["offset"] == "${" + prefix + "_offset:raw}"
            assert params["page_size"] == "${" + prefix + "_size:raw}"
            assert all(name not in str(params) for name in ("result_window", "group_dimension", "mean_scope"))
    stats = panels[111]
    assert len(stats["options"]["tables"]) == 6
    assert all(table["pagination"]["mode"] == "client" for table in stats["options"]["tables"])
    assert "request_offset" not in str(stats["targets"])
    assert "attempt_offset" not in str(stats["targets"])
    assert not {"page", "attempt_page", "result_view"}.intersection(variables)
    for name in ("result_window", "result_statistic", "group_dimension", "mean_scope"):
        assert variables[name]["hide"] == 2
        assert any(panel.get("type") == "volkovlabs-variable-panel"
                   and panel["options"]["variable"] == name for panel in panels.values())
    packaged = (DEPLOY / "observation/.dockerignore").read_text().splitlines()
    for path in (DEPLOY / "observation").glob("*.json"):
        assert "!" + path.name in packaged


def test_final_result_status_and_bucket_details_have_separate_query_scopes():
    dashboard = json.loads((DEPLOY / "observation/overview.json").read_text())
    panels = {panel["id"]: panel for top in dashboard["panels"] for panel in [top, *top.get("panels", [])]}
    status = panels[124]["targets"][0]
    assert status["root_selector"] == "$.summary"
    assert not {"from", "to"}.intersection(p["key"] for p in status["url_options"]["params"])
    details = panels[128]["targets"][0]
    assert details["url"].endswith("/series")
    assert {"time", "end_time", "value_text", "valid_sample_count", "expected_sample_count",
            "missing_sample_count", "unit", "availability", "unavailable_reason", "state"} <= {
        c["selector"] for c in details["columns"]}
    params = {p["key"]: p["value"] for p in details["url_options"]["params"]}
    assert params["metric"] == "${bucket_metric:raw}"
    assert params["from"] == "${__from}" and params["to"] == "${__to}"
    assert all(name not in str(params) for name in ("result_window", "request_offset", "attempt_offset"))
    for panel in panels.values():
        if panel["type"] == "timeseries" and any(t.get("url", "").endswith("/series") for t in panel["targets"]):
            assert "10秒" in panel["title"]
            assert "viewPanel=128" in panel["fieldConfig"]["defaults"]["links"][0]["url"]
