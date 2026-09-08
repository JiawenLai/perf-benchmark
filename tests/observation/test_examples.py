import json
from pathlib import Path

import yaml

from perf_benchmark.pipeline.contracts import ObservationSettings

ROOT = Path(__file__).resolve().parents[2] / "deploy/observation"


def test_standard_tool_configuration_and_dashboard_references():
    values = {p.name: yaml.safe_load(p.read_text()) for p in ROOT.glob("*.yaml")}
    ObservationSettings.parse(yaml.safe_load((ROOT.parent.parent / "examples/observation/observe.yaml").read_text()))
    assert values["prometheus.yaml"]["global"]["scrape_interval"] == "2s"
    assert set(values["compose.yaml"]["services"]) == {"observation"}
    assert set(values["compose.yaml"]["volumes"]) == {"observation"}
    assert values["compose.yaml"]["services"]["observation"]["volumes"][0] == "observation:/data"
    assert values["prometheus.yaml"]["scrape_configs"] == []  # No duplicate scraping alongside Alloy.
    datasources = {d["uid"] for d in values["datasources.yaml"]["datasources"]}
    assert datasources == {"prometheus", "tempo", "loki", "pyroscope"}
    for name in ("dashboard.json", "engines.json", "platform.json", "nsight.json"):
        dashboard = json.loads((ROOT / name).read_text())
        assert len({p["id"] for p in dashboard["panels"]}) == len(dashboard["panels"])
        assert all(p["datasource"]["uid"] in datasources for p in dashboard["panels"])
    dashboard = json.loads((ROOT / "dashboard.json").read_text())
    assert any("近似值" in p["title"] for p in dashboard["panels"])
    assert any(p["datasource"]["uid"] == "tempo" for p in dashboard["panels"])
    for path in (ROOT / "targets").glob("*.json"):
        assert json.loads(path.read_text()) == []  # No fictitious inference/GPU/profile endpoints.
