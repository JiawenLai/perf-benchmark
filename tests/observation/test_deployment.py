"""Deployment contracts and GPU command construction, without claiming real GPU validation."""

import json
import configparser
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
import yaml

from perf_benchmark.pipeline.contracts import ObservationSettings

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def test_benchmark_image_is_built_for_the_host_platform():
    script = (DEPLOY / "benchmark/deploy.sh").read_text(encoding="utf-8")
    assert "aarch64|arm64) BENCHMARK_PLATFORM=linux/arm64" in script
    assert "x86_64|amd64) BENCHMARK_PLATFORM=linux/amd64" in script
    assert 'export DOCKER_DEFAULT_PLATFORM="$BENCHMARK_PLATFORM"' in script
    compose = yaml.safe_load((DEPLOY / "benchmark/compose.yaml").read_text())
    platform = "${BENCHMARK_PLATFORM:?set BENCHMARK_PLATFORM to linux/amd64 or linux/arm64}"
    assert {service["platform"] for service in compose["services"].values()} == {platform}
    dockerfile = (DEPLOY / "benchmark/Dockerfile").read_text(encoding="utf-8")
    assert "COPY .build/benchmark-hub ./.build/benchmark-hub" in dockerfile
    assert "RUN python3 scripts/check-benchmark-hub.py" in dockerfile
    assert "check_native_extension.py" in dockerfile
    assert "openssl_armcap.configure()" in dockerfile
    assert "sve-probe.c" in dockerfile
    assert 'target-cpu=generic' in (DEPLOY / "benchmark/aarch64-cargo-config.toml").read_text(encoding="utf-8")
    guide = (ROOT / "docs/user-guide.md").read_text(encoding="utf-8")
    assert "--platform linux/arm64" in guide
    assert "docker buildx" in guide


def test_deploy_readme_locks_source_uv_and_local_docker_paths():
    text = (DEPLOY / "README.md").read_text(encoding="utf-8")
    assert "M5：待定" not in text
    assert "M5 待定" not in text
    assert "Path A" in text and "uv sync --extra observation" in text
    assert "Path B" in text and "deploy/benchmark" in text
    assert "不发布公共 PyPI 包或 deb" in text
    assert ".build/benchmark-hub/" in text
    assert "不推送镜像" in text


def test_benchmark_smoke_publishes_a_run_the_workbench_can_list():
    script = (DEPLOY / "benchmark/deploy.sh").read_text(encoding="utf-8")
    assert "--results-dir /work/results" in script
    assert "02-sweep-single-longbench" in script
    assert "mkdir -p /work/results" in script
    assert "/api/runs" in script
    assert "Docker Compose v2 is required" in script
    assert "Docker Compose v2 is required" in (DEPLOY / "observation/deploy.sh").read_text(encoding="utf-8")


def test_toolbox_observer_is_reachable_from_the_single_platform_container():
    value = yaml.safe_load((DEPLOY / "benchmark/run.yaml").read_text())
    settings = ObservationSettings.parse(value["observation"])
    assert settings.host == "0.0.0.0" and settings.port == 0
    assert settings.advertise_host == "perf-benchmark"
    assert settings.otlp_endpoint == "http://observation:4318/v1/traces"
    assert value["pipeline"]["saver"]["settings"]["path"].startswith("/work/results/")
    benchmark = yaml.safe_load((DEPLOY / "benchmark/compose.yaml").read_text())
    observation = yaml.safe_load((DEPLOY / "observation/compose.yaml").read_text())
    assert set(benchmark["services"]) == {"benchmark", "results", "workbench"}
    assert "ports" not in benchmark["services"]["benchmark"]
    toolbox_volumes = benchmark["services"]["benchmark"]["volumes"]
    assert benchmark["services"]["results"]["volumes"] == [
        mount.removesuffix(":ro") if mount.endswith((":/work/datasets:ro", ":/work/tokenizer:ro")) else mount
        for mount in toolbox_volumes
    ]
    assert "result-coordination:/work/cache/perf-benchmark/result-sealing" in toolbox_volumes
    assert "ports" not in benchmark["services"]["results"]
    gateway = benchmark["services"]["workbench"]
    assert gateway["ports"] == ["127.0.0.1:${WORKBENCH_PORT:-8088}:8088"]
    assert gateway["image"] == "nginx:1.30.5-alpine"
    assert gateway["depends_on"]["results"]["condition"] == "service_healthy"
    assert gateway["volumes"] == ["./workbench.nginx.conf:/etc/nginx/conf.d/default.conf:ro"]
    grafana = observation["services"]["observation"]["environment"]
    assert not any(":3000:3000" in port for port in observation["services"]["observation"]["ports"])
    assert grafana["GF_SECURITY_ALLOW_EMBEDDING"] == "true"
    assert grafana["GF_SERVER_SERVE_FROM_SUB_PATH"] == "true"
    assert grafana["WORKBENCH_INTERNAL_URL"] == "${WORKBENCH_INTERNAL_URL:-http://results:8088}"
    assert "GF_AUTH_ANONYMOUS_ENABLED" not in grafana
    assert "GF_SECURITY_COOKIE_SAMESITE" not in grafana
    assert "GRAFANA_PUBLIC_URL" not in benchmark["services"]["results"]["command"][-1]
    assert benchmark["networks"] == observation["networks"]
    for service, folder in [(benchmark["services"]["benchmark"], DEPLOY / "benchmark"),
                            (observation["services"]["observation"], DEPLOY / "observation")]:
        mounts = [v for v in service["volumes"] if "/targets:" in v or v.startswith("./targets:")]
        assert len(mounts) == 1
        assert (folder / mounts[0].split(":")[0]).resolve() == DEPLOY / "observation/targets"


def test_same_origin_gateway_preserves_grafana_login_and_live_websocket():
    config = (DEPLOY / "benchmark/workbench.nginx.conf").read_text()
    assert "location /grafana/" in config
    assert "absolute_redirect off;" in config
    assert "http://observation:3000" in config and "http://results:8088" in config
    assert "proxy_pass $grafana$request_uri;" in config
    assert "proxy_set_header Host $http_host;" in config
    assert "proxy_set_header Origin $http_origin;" in config
    assert "proxy_set_header Upgrade $http_upgrade;" in config
    assert "proxy_set_header Connection $workbench_connection;" in config
    assert "proxy_http_version 1.1;" in config
    assert "X-Frame-Options SAMEORIGIN" in config
    assert "frame-ancestors 'self'" in config
    assert 'export GF_SERVER_ROOT_URL="${GF_SERVER_ROOT_URL:-${WORKBENCH_PUBLIC_URL%/}/grafana/}"' in (
        DEPLOY / "observation/start.sh").read_text()
    assert '(3000, "/grafana/api/health")' in (DEPLOY / "observation/health.py").read_text()


def _dashboard_navigation():
    path = DEPLOY / "observation/workbench_links.py"
    spec = importlib.util.spec_from_file_location("dashboard_navigation", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_embedded_dashboards_preserve_queries_and_keep_deep_navigation_in_the_frame(tmp_path):
    module = _dashboard_navigation()
    original = {}
    for name in ("runs.json", "overview.json"):
        value = json.loads((DEPLOY / "observation" / name).read_text())
        original[name] = value
    module.render(DEPLOY / "observation", tmp_path, "https://example.test/",
                  datasource_filename="datasources.minimal.yaml")
    first = {name: (tmp_path / "dashboards" / name).read_text() for name in original}
    module.render(DEPLOY / "observation", tmp_path, "https://other.example.test",
                  datasource_filename="datasources.minimal.yaml")
    assert first == {name: (tmp_path / "dashboards" / name).read_text() for name in original}

    changed = []

    def compare(before, after, location=""):
        if isinstance(before, dict):
            assert before.keys() == after.keys()
            if isinstance(before.get("url"), str) and "targetBlank" in before:
                assert after["targetBlank"] is False
                after["targetBlank"] = before["targetBlank"]
            if isinstance(before.get("url"), str) and after["url"] != before["url"]:
                assert location == "links.0"
                assert after["url"] == "/grafana" + before["url"]
                changed.append(before["url"])
                after["url"] = before["url"]
            for key in before:
                compare(before[key], after[key], f"{location}.{key}" if location else key)
        elif isinstance(before, list):
            assert len(before) == len(after)
            for index, (left, right) in enumerate(zip(before, after)):
                compare(left, right, f"{location}.{index}")
        else:
            assert before == after

    for name, before in original.items():
        after = json.loads(first[name])
        assert all(link.get("title") != "打开压测工作台" for link in after["links"])
        compare(before, after)
    assert changed == ["/d/perf-runs"]


@pytest.mark.parametrize("base", ["", "ftp://example.test", "https://user:secret@example.test",
                                  "https://@example.test", "https://:@example.test",
                                  "https://example.test/bench", "https://example.test/?q=x",
                                  "https://example.test/#run", "https://example.test/\n",
                                  "http://example.test:70000"])
def test_standard_gateway_rejects_ambiguous_public_origins_before_provisioning(tmp_path, base):
    with pytest.raises(ValueError):
        _dashboard_navigation().render(DEPLOY / "observation", tmp_path, base,
                                       datasource_filename="datasources.minimal.yaml")
    assert not list(tmp_path.iterdir())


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
def test_dcgm_launch_uses_selected_runtime_and_waits_for_metrics(tmp_path, runtime):
    binary = tmp_path / runtime
    capture = tmp_path / "argv.jsonl"
    binary.write_text(f"#!{sys.executable}\nimport os,sys,json\n"
                      "with open(os.environ['ARGV_CAPTURE'],'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n")
    binary.chmod(0o755)
    curl = tmp_path / "curl"
    curl.write_text("#!/bin/sh\nprintf 'DCGM_FI_DEV_GPU_UTIL{gpu=\"0\"} 0\\n'\n")
    curl.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "ARGV_CAPTURE": str(capture),
           "NERDCTL_NAMESPACE": "diagnostics", "DCGM_EXPORTER_IMAGE": "exporter:pinned",
           "GPU_BIND_IP": "192.0.2.10"}
    completed = subprocess.run(["bash", str(DEPLOY / "gpu/dcgm.sh"), runtime, "up"], env=env,
                               check=True, capture_output=True, text=True, timeout=10)
    dcgm = json.loads(capture.read_text())
    prefix = ["--namespace", "diagnostics"] if runtime == "nerdctl" else []
    assert dcgm[:len(prefix) + 1] == [*prefix, "run"]
    assert dcgm[dcgm.index("--cap-add") + 1] == "SYS_ADMIN"
    assert dcgm[dcgm.index("--gpus") + 1] == "all"
    assert "--privileged" not in dcgm
    assert dcgm[dcgm.index("-p") + 1] == "192.0.2.10:9400:9400"
    counters = DEPLOY / "gpu/dcgm-counters.csv"
    assert dcgm[dcgm.index("--mount") + 1] == f"type=bind,src={counters},dst=/etc/dcgm-exporter/perf.csv,readonly"
    assert "exporter:pinned" in dcgm
    assert completed.stdout == "DCGM ready: 192.0.2.10:9400\n"


def test_packaged_dashboard_controls_preserve_query_boundaries():
    dashboard_text = (DEPLOY / "observation/overview.json").read_text()
    dashboard = json.loads(dashboard_text)

    def flatten(panels):
        for panel in panels:
            yield panel
            yield from flatten(panel.get("panels", ()))

    panels = {panel["id"]: panel for panel in flatten(dashboard["panels"])}
    variables = {item["name"]: item for item in dashboard["templating"]["list"]}
    linked_variables = set(re.findall(r"\$\{(\w+):queryparam\}", dashboard_text))
    assert linked_variables <= variables.keys()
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
    assert not {"page", "attempt_page", "result_view", "capture"}.intersection(variables)
    for name in ("result_window", "result_statistic", "group_dimension", "mean_scope"):
        assert variables[name]["hide"] == 2
        assert any(panel.get("type") == "volkovlabs-variable-panel"
                   and panel["options"]["variable"] == name for panel in panels.values())
    packaged = (DEPLOY / "observation/.dockerignore").read_text().splitlines()
    for path in (DEPLOY / "observation").glob("*.json"):
        assert "!" + path.name in packaged


def test_gpu_memory_dashboard_keeps_native_mib_values_with_iec_display():
    from perf_benchmark.app.results.monitor import METRICS

    dashboard = json.loads((DEPLOY / "observation/overview.json").read_text())
    memory = next(panel for panel in dashboard["panels"] if panel["id"] == 53)
    assert METRICS["DCGM_FI_DEV_FB_USED"][1] == "MiB"
    assert memory["fieldConfig"]["defaults"]["unit"] == "mbytes"
    assert len(memory["targets"]) == 1
    assert re.fullmatch(r"DCGM_FI_DEV_FB_USED\{(?:[^{}]|\$\{[^{}]+\})*\}", memory["targets"][0]["expr"])


def test_ascend_dashboard_queries_raw_per_card_gauges_in_run_scope():
    dashboard = json.loads((DEPLOY / "observation/overview.json").read_text())
    panels = [panel for top in dashboard["panels"] for panel in [top, *top.get("panels", [])]]
    for metric, unit in (("npu_chip_info_utilization", "percent"), ("npu_chip_info_hbm_used_memory", "decmbytes"),
                         ("npu_chip_info_power", "watt"), ("npu_chip_info_hbm_total_memory", "decmbytes"),
                         ("npu_chip_info_temperature", "celsius"), ("npu_chip_info_health_status", "short")):
        panel, = [p for p in panels if any(t.get("expr", "").startswith(metric + "{") for t in p.get("targets", []))]
        target, = panel["targets"]
        assert panel["fieldConfig"]["defaults"]["unit"] == unit
        assert all(s in target["expr"] for s in ('job="gpu"', 'benchmark_run_id="$run"', 'observer_replay="0"',
                                                 'id!=""', 'instance!=""', '${npu_instance}', '${npu_id}'))
        assert "{{id}}" in target["legendFormat"] and "{{instance}}" in target["legendFormat"]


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


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ascend_hbm_setup_enables_only_hbm_and_keeps_one_backup(tmp_path):
    setup = _load(DEPLOY / "gpu/ascend-hbm.py", "ascend_hbm_setup")
    path = tmp_path / "metricConfiguration.json"
    previous = [
        {"metricsGroup": "npu", "state": "ON", "intervalSeconds": 5},
        {"metricsGroup": "hbm", "state": "OFF", "intervalSeconds": 10},
        {"metricsGroup": "roce", "state": "OFF", "intervalSeconds": 60},
    ]
    raw = json.dumps(previous, indent=2).encode() + b"\n"
    path.write_bytes(raw)
    path.chmod(0o640)

    backup = setup.enable_hbm(path)

    assert backup.read_bytes() == raw
    assert path.read_bytes() == raw.replace(b'"OFF"', b'"ON"', 1)
    assert path.stat().st_mode & 0o777 == backup.stat().st_mode & 0o777 == 0o640
    assert setup.enable_hbm(path) is None
    assert set(tmp_path.iterdir()) == {path, backup}


@pytest.mark.parametrize("values", [[], ['{id="0"} 42'], ['{id="0"} 42', '{id="1"} NaN']])
def test_ascend_hbm_check_rejects_missing_or_partial_hbm_from_reachable_exporter(monkeypatch, values):
    health = _load(DEPLOY / "observation/health.py", "observation_health")
    payload = "\n".join(["machine_npu_nums 2", 'npu_chip_info_utilization{id="0"} 0',
                         'npu_chip_info_utilization{id="1"} 1',
                         *("npu_chip_info_hbm_used_memory" + v for v in values)])
    monkeypatch.setattr(health, "urlopen", lambda *_a, **_kw: io.BytesIO(payload.encode()))
    with pytest.raises(RuntimeError, match="HBM.*hbm"):
        health.check_ascend_hbm("http://ascend:8082/metrics")


def test_ascend_hbm_check_accepts_all_cards_including_zero_usage(monkeypatch):
    health = _load(DEPLOY / "observation/health.py", "observation_health")
    payload = b'''machine_npu_nums{host="ascend"} 2
npu_chip_info_utilization{id="2"} 1
npu_chip_info_utilization{id="4"} 2
npu_chip_info_hbm_used_memory{id="2"} 0 1760000000000
npu_chip_info_hbm_used_memory{name="910B2",id="4"} 64
'''
    monkeypatch.setattr(health, "urlopen", lambda *_a, **_kw: io.BytesIO(payload))
    assert health.check_ascend_hbm("http://ascend:8082/metrics") == 2


@pytest.mark.parametrize("exit_status", [0, 1])
def test_combined_deploy_checks_configured_ascend_hbm_from_observation(tmp_path, combined_deployment, exit_status):
    deploy = combined_deployment
    env_file = deploy / ".env"
    urls = "http://ascend-one:8082/metrics\nhttps://ascend-two:8082/metrics"
    env_file.write_text(f"WORKBENCH_GRAFANA=off\nOBSERVATION_ASCEND_HBM_URLS='{urls}'\n")
    docker = tmp_path / "docker"
    log = tmp_path / "docker.log"
    docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_LOG"\n'
                      f'case "$*" in *--ascend-hbm*) exit {exit_status};; esac\n')
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
           "DEPLOY_ENV_FILE": str(env_file), "DOCKER_LOG": str(log)}

    result = subprocess.run(["bash", str(deploy / "deploy.sh")], env=env,
                            capture_output=True, text=True, timeout=10)

    expected = "exec -T observation python /opt/observation/health.py --ascend-hbm=" + urls
    assert expected in log.read_text()
    assert result.returncode == exit_status
    assert ("Observation full ready" in result.stdout) == (exit_status == 0)


@pytest.mark.parametrize("urls", ["--help", "   "])
def test_ascend_hbm_cli_rejects_non_url_configuration(urls):
    result = subprocess.run([sys.executable, str(DEPLOY / "observation/health.py"), f"--ascend-hbm={urls}"],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "Ascend /metrics URL" in result.stderr


def test_default_up_is_minimal_and_full_is_explicit(tmp_path):
    script = DEPLOY / "observation/deploy.sh"
    assert script.stat().st_mode & 0o111
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "docker.log"
    (fake / "docker").write_text(
        "#!/bin/sh\nprintf 'ENV:%s\\n' \"${OBSERVATION_PROFILE:-}\" >> \"$DOCKER_LOG\"\n"
        "printf '%s\\n' \"$*\" >> \"$DOCKER_LOG\"\nexit 0\n", encoding="utf-8")
    (fake / "docker").chmod(0o755)
    env_file = tmp_path / "env"
    env_file.write_text("GRAFANA_ADMIN_PASSWORD=test-password\nOBSERVATION_PROFILE=full\n", encoding="utf-8")
    base = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "DOCKER_LOG": str(log),
            "DEPLOY_ENV_FILE": str(env_file)}

    def run(*args):
        log.write_text("", encoding="utf-8")
        completed = subprocess.run(["bash", str(script), *args], env=base, check=False,
                                   capture_output=True, text=True, timeout=10)
        return completed, log.read_text(encoding="utf-8")

    minimal, recorded = run("up")
    assert minimal.returncode == 0, minimal.stderr
    assert "compose.full.yaml" not in recorded
    assert "ENV:minimal\n" in recorded
    assert "3100:3100" not in recorded and "4040:4040" not in recorded and "9999:9999" not in recorded
    assert "--wait" in recorded
    assert "Observation minimal ready" in minimal.stdout

    full, recorded = run("up", "full")
    assert full.returncode == 0, full.stderr
    assert "compose.full.yaml" in recorded
    assert "ENV:full\n" in recorded
    assert "Observation full ready" in full.stdout

    env_file.write_text("OBSERVATION_PROFILE=direct\n", encoding="utf-8")
    base.pop("GRAFANA_ADMIN_PASSWORD", None)
    direct, recorded = run("up", "direct")
    assert direct.returncode == 0, direct.stderr
    assert "compose.direct.yaml" in recorded
    assert "compose.full.yaml" not in recorded
    assert "ENV:direct\n" in recorded
    assert "Observation direct ready" in direct.stdout
    for action in ("status", "logs", "stop"):
        completed, recorded = run(action, "direct")
        assert completed.returncode == 0, completed.stderr
        assert "compose.direct.yaml" in recorded

    rejected, _ = run("up", "both")
    assert rejected.returncode == 2


def test_direct_profile_scrapes_existing_targets_and_starts_only_prometheus():
    observation = DEPLOY / "observation"
    profile = _load(observation / "observation_profile.py", "observation_profile")
    health = _load(observation / "health.py", "observation_health")
    supervisor = configparser.ConfigParser()
    supervisor.read_string(profile.render_supervisor((observation / "supervisord.conf").read_text(), "direct"))
    assert {name for name in supervisor.sections() if name.startswith("program:")} == {"program:prometheus"}
    command = supervisor["program:prometheus"]["command"].split()
    assert "--config.file=/etc/observation/prometheus.direct.yaml" in command
    assert "--enable-feature=exemplar-storage" in command
    assert "--storage.tsdb.retention.time=168h" in command
    assert "--storage.tsdb.path=/data/prometheus" in command
    assert "--web.enable-remote-write-receiver" not in command
    assert health.endpoints("direct") == ((9090, "/-/ready"),)
    assert "!prometheus.direct.yaml" in (observation / ".dockerignore").read_text().splitlines()
    assert "prometheus.direct.yaml" in (observation / "Dockerfile").read_text()

    direct = yaml.safe_load((observation / "compose.direct.yaml").read_text())
    minimal = yaml.safe_load((observation / "compose.yaml").read_text())
    service = direct["services"]["observation"]
    assert direct["name"] == minimal["name"]
    assert direct["networks"] == minimal["networks"]
    assert service["container_name"] == minimal["services"]["observation"]["container_name"]
    assert service["environment"] == {"OBSERVATION_PROFILE": "direct"}
    assert {item.split(":")[-1] for item in service["ports"]} == {"9090"}
    assert service["volumes"] == ["observation:/data", "./targets:/etc/alloy/targets:ro"]

    prometheus = yaml.safe_load((observation / "prometheus.direct.yaml").read_text())
    assert prometheus["global"]["metric_name_validation_scheme"] == "legacy"
    jobs = {job["job_name"]: job for job in prometheus["scrape_configs"]}
    assert set(jobs) == {"perf-benchmark", "inference", "gpu", "gpu-shared", "observation-platform"}
    assert all(job["fallback_scrape_protocol"] == "PrometheusText0.0.4" for job in jobs.values())
    for name, suffix, interval, timeout, refresh in (
        ("perf-benchmark", "benchmark", "2s", "1s", "1s"),
        ("inference", "engines", "5s", "3s", "5s"),
        ("gpu", "gpu", "5s", "3s", "5s"),
        ("gpu-shared", "shared-gpu", "5s", "3s", "5s"),
    ):
        job = jobs[name]
        assert (job["scrape_interval"], job["scrape_timeout"]) == (interval, timeout)
        assert job["file_sd_configs"] == [{"files": [f"/etc/alloy/targets/*.{suffix}.json"],
                                           "refresh_interval": refresh}]
    assert jobs["inference"]["metric_name_validation_scheme"] == "utf8"
    assert jobs["gpu-shared"]["honor_labels"] is False
    assert jobs["gpu-shared"]["relabel_configs"] == [{
        "source_labels": ["gpu_target_id"], "regex": "[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", "action": "keep",
    }]
    assert jobs["observation-platform"]["static_configs"] == [
        {"targets": ["127.0.0.1:9090"], "labels": {"service_name": "prometheus"}},
    ]
    assert yaml.safe_load((observation / "prometheus.yaml").read_text())["scrape_configs"] == []


def test_minimal_profile_omits_loki_pyroscope_ports_processes_and_datasources():
    observation = yaml.safe_load((DEPLOY / "observation/compose.yaml").read_text())
    published = {item.split(":")[-1] for item in observation["services"]["observation"]["ports"]}
    assert {"12345", "4317", "4318", "9090", "3200"} <= published
    assert not {"3100", "4040", "9999"}.intersection(published)
    assert observation["services"]["observation"]["environment"]["OBSERVATION_PROFILE"] == "${OBSERVATION_PROFILE:-minimal}"
    full = yaml.safe_load((DEPLOY / "observation/compose.full.yaml").read_text())
    assert {item.split(":")[-1] for item in full["services"]["observation"]["ports"]} == {"3100", "4040", "9999"}
    assert full["services"]["observation"]["environment"]["OBSERVATION_PROFILE"] == "full"

    profile = _load(DEPLOY / "observation/observation_profile.py", "observation_profile")
    health = _load(DEPLOY / "observation/health.py", "observation_health")
    template = (DEPLOY / "observation/supervisord.conf").read_text(encoding="utf-8")
    full_supervisor = profile.render_supervisor(template, "full")
    assert "[program:loki]" in full_supervisor and "[program:pyroscope]" in full_supervisor
    minimal_supervisor = profile.render_supervisor(template, "minimal")
    assert profile.render_supervisor(template, None) == minimal_supervisor
    assert "[program:loki]" not in minimal_supervisor and "[program:pyroscope]" not in minimal_supervisor
    assert "[program:grafana]" in minimal_supervisor and "[program:alloy]" in minimal_supervisor
    parsed = configparser.ConfigParser()
    parsed.read_string(minimal_supervisor)
    assert "--storage.tsdb.retention.time=168h" in parsed["program:prometheus"]["command"].split()
    assert {port for port, _ in health.endpoints("minimal")} == {12345, 9090, 3200, 3000}
    assert {port for port, _ in health.endpoints("full")} == {12345, 9090, 3200, 3100, 4040, 3000}
    assert '(3000, "/grafana/api/health")' in (DEPLOY / "observation/health.py").read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        health.endpoints("both")

    minimal_sources = yaml.safe_load((DEPLOY / "observation/datasources.minimal.yaml").read_text())
    assert {item["uid"] for item in minimal_sources["datasources"]} == {"benchmark-results", "prometheus", "tempo"}
    assert "deleteDatasources" not in minimal_sources
    tempo = next(item for item in minimal_sources["datasources"] if item["uid"] == "tempo")
    assert "tracesToLogsV2" not in tempo["jsonData"]
    full_sources = yaml.safe_load((DEPLOY / "observation/datasources.yaml").read_text())
    assert {item["uid"] for item in full_sources["datasources"]} == {
        "benchmark-results", "prometheus", "tempo", "loki", "pyroscope"}

    assert profile.alloy_filename("minimal") == "config.minimal.alloy"
    assert profile.alloy_filename("full") == "config.alloy"
    assert profile.datasource_filename(None) == "datasources.minimal.yaml"
    minimal_alloy = (DEPLOY / "observation/config.minimal.alloy").read_text(encoding="utf-8")
    for banned in ("3100", "4040", "9999", "loki.", "pyroscope."):
        assert banned not in minimal_alloy
    assert "otelcol.exporter.otlp.tempo.input" in minimal_alloy
    assert "prometheus.remote_write" in minimal_alloy
    full_alloy = (DEPLOY / "observation/config.alloy").read_text(encoding="utf-8")
    assert "127.0.0.1:3100" in full_alloy and "127.0.0.1:4040" in full_alloy
    assert "listen_port    = 9999" in full_alloy
    assert "loki.write" in full_alloy and "pyroscope.receive_http" in full_alloy
    starter = (DEPLOY / "observation/start.sh").read_text(encoding="utf-8")
    assert "alloy_filename" in starter and "datasource_filename" in starter
    dashboard = json.loads((DEPLOY / "observation/overview.json").read_text())
    panels = [child for panel in dashboard["panels"] for child in [panel, *panel.get("panels", [])]]
    described = {panel["title"]: panel.get("description", "") for panel in panels}
    assert "缺失" in described["Benchmark logs · 仅 full 档 Loki"]
    assert "不把缺失填成零" in described["Benchmark logs · 仅 full 档 Loki"]
    assert "缺失" in described["Alloy CPU profile · 仅 full 档 Pyroscope"]
    assert ObservationSettings().enabled is False


def _collector_memory_budget(filename):
    text = (DEPLOY / "observation" / filename).read_text()
    block = re.search(r'otelcol\.processor\.memory_limiter "local" \{(.*?)\n\}', text, re.S)
    assert block is not None

    def size(name):
        value = re.search(rf'^\s*{name}\s*=\s*"(\d+)(MiB|GiB)"\s*$', block[1], re.M)
        assert value is not None
        return int(value[1]) * {"MiB": 1024 ** 2, "GiB": 1024 ** 3}[value[2]]

    return size("limit"), size("spike_limit")


def test_full_collector_budget_does_not_refuse_observed_baseline_heap():
    hard, spike = _collector_memory_budget("config.alloy")
    # Real full collector heap at a reproduced nonempty OTLP 503, not process RSS.
    observed_heap_alloc_bytes = 317_352_496
    assert 0 < spike < hard
    assert observed_heap_alloc_bytes < hard - spike


def test_full_gc_budget_is_confined_to_alloy_and_below_trace_refusal_limit():
    profile = _load(DEPLOY / "observation/observation_profile.py", "observation_profile")
    template = (DEPLOY / "observation/supervisord.conf").read_text()
    baseline, full, minimal = (configparser.ConfigParser() for _ in range(3))
    baseline.read_string(template)
    full.read_string(profile.render_supervisor(template, "full"))
    minimal.read_string(profile.render_supervisor(template, "minimal"))
    budget = re.fullmatch(r'GOMEMLIMIT="(\d+)MiB"', full["program:alloy"].get("environment", ""))
    assert budget is not None
    gc_bytes = int(budget[1]) * 1024 ** 2
    hard, spike = _collector_memory_budget("config.alloy")
    observed_go_sys_bytes = 506_616_184
    assert observed_go_sys_bytes < gc_bytes <= hard - spike
    full.remove_option("program:alloy", "environment")
    assert {s: dict(full[s]) for s in full.sections()} == {s: dict(baseline[s]) for s in baseline.sections()}
    assert dict(minimal["program:alloy"]) == dict(baseline["program:alloy"])


def test_full_observation_can_disable_grafana_without_disabling_trace():
    observation = DEPLOY / "observation"
    profile = _load(observation / "observation_profile.py", "observation_profile")
    health = _load(observation / "health.py", "observation_health")
    supervisor = configparser.ConfigParser()
    supervisor.read_string(profile.render_supervisor(
        (observation / "supervisord.conf").read_text(), "full", grafana=False))
    assert {section.removeprefix("program:") for section in supervisor.sections()
            if section.startswith("program:")} == {"alloy", "prometheus", "tempo", "loki", "pyroscope"}
    assert (3200, "/ready") in health.endpoints("full", grafana=False)
    assert all(port != 3000 for port, _ in health.endpoints("full", grafana=False))


def test_minimal_collector_keeps_its_original_memory_budget():
    assert _collector_memory_budget("config.minimal.alloy") == (256 * 1024 ** 2, 64 * 1024 ** 2)


def test_default_compose_serves_presets_and_can_launch_runs():
    compose = yaml.safe_load((DEPLOY / "benchmark/compose.yaml").read_text())
    enabled = compose["services"]["results"]
    assert enabled["stop_grace_period"] == "60s"
    assert "PERF_WORKBENCH_PRESETS" not in enabled["environment"]
    command = enabled["command"]
    assert command[command.index("--config-root") + 1] == "/work/config"
    assert "workspace:/work:ro" not in enabled["volumes"]
    assert "workspace:/work" in enabled["volumes"]
    assert "result-coordination:/work/cache/perf-benchmark/result-sealing" in enabled["volumes"]
    assert any(item.endswith(":/work/config") for item in enabled["volumes"])
    assert any(item.endswith(":/work/datasets") for item in enabled["volumes"])
    assert any(item.endswith(":/work/tokenizer") for item in enabled["volumes"])
    benchmark = compose["services"]["benchmark"]["volumes"]
    assert any(item.endswith(":/work/datasets:ro") for item in benchmark)
    assert any(item.endswith(":/work/tokenizer:ro") for item in benchmark)
    assert any(item.endswith(":/work/targets") for item in enabled["volumes"])
    assert any(item.endswith(":/work/logs") for item in enabled["volumes"])
    assert enabled["environment"]["PERF_TARGET_API_KEY"] == "${PERF_TARGET_API_KEY:-}"


@pytest.fixture
def benchmark_deployment(tmp_path):
    project = tmp_path / "checkout"
    directory = project / "deploy/benchmark"
    directory.mkdir(parents=True)
    for name in ("deploy.sh", "run.yaml", "compose.yaml"):
        (directory / name).write_bytes((DEPLOY / "benchmark" / name).read_bytes())
    stage = project / ".build/benchmark-hub"
    stage.mkdir(parents=True)
    # Docker is stubbed below: these are command-planning inputs, not a wheel build.
    # Keep the preflight real without relying on the checkout's ignored release files.
    wheel = stage / "benchmark_hub-0.1.0-py3-none-any.whl"
    wheel.write_bytes(b"isolated deployment fixture\n")
    (stage / "manifest.json").write_text(json.dumps({
        "version": "0.1.0", "wheel": wheel.name,
        "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
    }), encoding="utf-8")
    return directory / "deploy.sh", stage


@pytest.mark.parametrize("action", ["up", "build"])
@pytest.mark.parametrize("missing", ["benchmark_hub-0.1.0-py3-none-any.whl", "manifest.json"])
def test_benchmark_deploy_requires_both_release_inputs_before_docker(
    tmp_path, benchmark_deployment, action, missing,
):
    script, stage = benchmark_deployment
    (stage / missing).unlink()
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "docker.log"
    (fake / "docker").write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$DOCKER_LOG\"\nexit 0\n", encoding="utf-8")
    (fake / "docker").chmod(0o755)
    completed = subprocess.run(
        ["bash", str(script), action], check=False, capture_output=True, text=True, timeout=10,
        env={**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "DOCKER_LOG": str(log)},
    )
    assert completed.returncode == 2
    assert "Missing benchmark-hub 0.1.0 release input" in completed.stderr
    assert not log.exists()
    assert not (script.parent / "config").exists()


def test_plain_up_offers_web_launch(tmp_path, benchmark_deployment):
    script, _ = benchmark_deployment
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "docker.log"
    (fake / "docker").write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$DOCKER_LOG\"\nexit 0\n", encoding="utf-8")
    (fake / "docker").chmod(0o755)
    env_file = tmp_path / "env"
    env_file.touch()
    config, data, tokenizer = tmp_path / "config", tmp_path / "data", tmp_path / "tokenizer"
    base = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "DOCKER_LOG": str(log),
            "DEPLOY_ENV_FILE": str(env_file), "BENCHMARK_CONFIG": str(config),
            "BENCHMARK_DATA": str(data), "BENCHMARK_TOKENIZER": str(tokenizer)}

    def run(*args):
        log.write_text("", encoding="utf-8")
        completed = subprocess.run(["bash", str(script), *args], env=base, check=False,
                                   capture_output=True, text=True, timeout=10)
        return completed, log.read_text(encoding="utf-8")

    plain, recorded = run("up")
    assert plain.returncode == 0, plain.stderr
    assert "compose.yaml" in recorded
    assert "Start a benchmark:" in plain.stdout
    assert "#/control" in plain.stdout
    rejected, _ = run("up", "control")
    assert rejected.returncode == 2
    extra, _ = run("up", "web-start")
    assert extra.returncode == 2


@pytest.fixture
def combined_deployment(benchmark_deployment):
    benchmark_script, _ = benchmark_deployment
    deploy = benchmark_script.parent.parent
    (deploy / "deploy.sh").write_bytes((DEPLOY / "deploy.sh").read_bytes())
    (deploy / "observation").mkdir()
    for script in (DEPLOY / "observation").glob("*.sh"):
        (deploy / "observation" / script.name).write_bytes(script.read_bytes())
    return deploy


@pytest.mark.parametrize("entry,args", [("deploy.sh", ["--grafana", "on"]), ("observation/deploy.sh", ["up"])])
@pytest.mark.parametrize("injected", [None, "", "runtime-fixture"])
def test_grafana_password_from_environment_or_legacy_config(tmp_path, combined_deployment, entry, args, injected):
    config = tmp_path / "legacy.env"
    config.write_text("GRAFANA_ADMIN_PASSWORD=replace-with-a-long-random-password\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "docker").write_text(
        '#!/bin/sh\ncase "$*" in *" up -d"*) [ "$GRAFANA_ADMIN_PASSWORD" = runtime-fixture ] || exit 78;; esac\n'
    )
    (fake / "docker").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "DEPLOY_ENV_FILE": str(config)}
    env.pop("GRAFANA_ADMIN_PASSWORD", None)
    if injected is not None:
        env["GRAFANA_ADMIN_PASSWORD"] = injected
    result = subprocess.run(["bash", str(combined_deployment / entry), *args], env=env, capture_output=True, text=True)
    if injected:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode == 2 and "GRAFANA_ADMIN_PASSWORD" in result.stderr
    assert "runtime-fixture" not in result.stderr


@pytest.mark.parametrize("password", ["", "replace-with-a-long-random-password"])
def test_grafana_container_rejects_missing_or_example_password_before_initialization(tmp_path, password):
    fake = tmp_path / "mkdir"
    fake.write_text("#!/bin/sh\nexit 78\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "GF_SECURITY_ADMIN_PASSWORD": password,
           "OBSERVATION_PROFILE": "full", "OBSERVATION_GRAFANA_ENABLED": "true"}
    result = subprocess.run(["sh", str(DEPLOY / "observation/start.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 2 and "GF_SECURITY_ADMIN_PASSWORD" in result.stderr


def test_image_build_contexts_keep_the_password_validator_and_exclude_local_secrets():
    observation = DEPLOY / "observation"
    assert "!grafana-password.sh" in (observation / ".dockerignore").read_text().splitlines()
    assert any("grafana-password.sh" in line.split() and line.endswith(" /opt/observation/")
               for line in (observation / "Dockerfile").read_text().splitlines() if line.startswith("COPY "))
    rules = (ROOT / ".dockerignore").read_text().splitlines()
    assert rules.index("deploy/.env*") > rules.index("!deploy/")


@pytest.mark.parametrize("grafana", [None, "on", "off"])
@pytest.mark.parametrize("public_url", [None, "https://bench.example.org/"])
def test_one_command_docker_start_wires_private_ports_and_trace(tmp_path, combined_deployment, grafana, public_url):
    deploy = combined_deployment
    config = deploy / ".env"
    password_line = "GRAFANA_ADMIN_PASSWORD=fixture-password\n" if grafana == "on" else ""
    public_url_line = f"WORKBENCH_PUBLIC_URL={public_url}\n" if public_url else ""
    config.write_text("WORKBENCH_PORT=8088\nPERF_WORKBENCH_TRACE_MODE=benchmark\n" + password_line + public_url_line)
    fake = tmp_path / "bin"
    fake.mkdir()
    log = tmp_path / "docker.log"
    (fake / "docker").write_text(
        '#!/bin/sh\nprintf "%s | %s | %s | %s | %s | %s | %s\\n" "$*" '
        '"$WORKBENCH_PORT" "$WORKBENCH_PUBLIC_URL" "$OBSERVATION_GRAFANA_ENABLED" '
        '"$WORKBENCH_GRAFANA_URL" "$PERF_WORKBENCH_TRACE_MODE" '
        '"$PERF_WORKBENCH_TRACE_SAMPLE_RATE" >> "$DOCKER_LOG"\n')
    (fake / "docker").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}",
           "DOCKER_LOG": str(log), "DEPLOY_ENV_FILE": str(config)}
    env.pop("GRAFANA_ADMIN_PASSWORD", None)
    env.pop("WORKBENCH_PUBLIC_URL", None)
    env.pop("WORKBENCH_GRAFANA", None)
    grafana_args = ["--grafana", grafana] if grafana else []
    completed = subprocess.run(
        ["bash", str(deploy / "deploy.sh"), "--port", "18091", *grafana_args,
         "--trace-mode", "observe", "--trace-sample-rate", "0.25"],
        env=env, check=False, capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0, completed.stderr
    commands = log.read_text().splitlines()
    assert any("benchmark/compose.yaml build" in line for line in commands)
    assert any("benchmark/compose.yaml up -d --wait" in line for line in commands)
    assert any("compose.full.yaml" in line and "compose.private.yaml up -d --build --wait" in line
               for line in commands)
    url = public_url.rstrip("/") if public_url else "http://127.0.0.1:18091"
    enabled = "false" if grafana == "off" else "true"
    grafana_url = "" if grafana == "off" else url + "/grafana"
    assert all(line.endswith(f"| 18091 | {url} | {enabled} | {grafana_url} | observe | 0.25")
               for line in commands)
    assert ("/grafana/" in completed.stdout) == (grafana != "off")
    password_file = deploy / ".env.grafana-password"
    if grafana is None:
        password = password_file.read_text().strip()
        assert len(password) >= 32 and password_file.stat().st_mode & 0o077 == 0
        assert password not in completed.stdout + completed.stderr
        again = subprocess.run(["bash", str(deploy / "deploy.sh")], env=env,
                               capture_output=True, text=True, check=True)
        assert password_file.read_text().strip() == password
        assert password not in again.stdout + again.stderr
    else:
        assert not password_file.exists()


def test_minimal_and_full_docs_keep_sqlite_as_the_official_result():
    texts = [(ROOT / name).read_text(encoding="utf-8") for name in (
        "deploy/README.md", "deploy/observation/README.md", "docs/user-guide.md")]
    for text in texts:
        assert "minimal" in text and "up full" in text
        assert "8088/#/runs" in text
        assert "3100" in text and "4040" in text and "9999" in text
    guide = texts[2]
    assert "observation.enabled: false" in guide or "默认值 `false`" in guide
    assert "不把缺失填成零" in guide or "不填零" in guide
