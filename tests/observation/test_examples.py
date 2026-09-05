import json
from pathlib import Path

import yaml

from perf_benchmark.pipeline.contracts import ObservationSettings

ROOT = Path(__file__).resolve().parents[2] / "examples/observation"


def test_standard_tool_configuration_and_dashboard_references():
    values = {p.name: yaml.safe_load(p.read_text()) for p in ROOT.glob("*.yaml")}
    ObservationSettings.parse(values["observe.yaml"])
    assert values["prometheus.yaml"]["global"]["scrape_interval"] == "2s"
    assert set(values["compose.yaml"]["services"]) == {"collector", "tempo", "prometheus", "grafana"}
    assert values["collector.yaml"]["service"]["pipelines"]["traces"]["exporters"] == ["otlp"]
    dashboard = json.loads((ROOT / "dashboard.json").read_text())
    assert len({p["id"] for p in dashboard["panels"]}) == len(dashboard["panels"])
    datasources = {d["uid"] for d in values["datasources.yaml"]["datasources"]}
    assert all(p["datasource"]["uid"] in datasources for p in dashboard["panels"])
    assert any("近似值" in p["title"] for p in dashboard["panels"])
    assert any(p["datasource"]["uid"] == "tempo" for p in dashboard["panels"])
