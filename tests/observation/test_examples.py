import json
from pathlib import Path

import yaml

from perf_benchmark.pipeline.contracts import ObservationSettings

ROOT = Path(__file__).resolve().parents[2] / "deploy/observation"


class ComposeLoader(yaml.SafeLoader):
    """Read Compose's sequence reset in the private deployment override."""


ComposeLoader.add_constructor("!reset", yaml.SafeLoader.construct_sequence)


def test_standard_tool_configuration_and_dashboard_references():
    values = {p.name: yaml.load(p.read_text(), Loader=ComposeLoader) for p in ROOT.glob("*.yaml")}
    ObservationSettings.parse(yaml.safe_load((ROOT.parent.parent / "examples/observation/observe.yaml").read_text()))
    assert values["prometheus.yaml"]["global"]["scrape_interval"] == "2s"
    assert set(values["compose.yaml"]["services"]) == {"observation"}
    assert set(values["compose.yaml"]["volumes"]) == {"observation"}
    assert values["compose.yaml"]["services"]["observation"]["volumes"][0] == "observation:/data"
    assert values["compose.private.yaml"]["services"]["observation"]["ports"] == []
    assert values["prometheus.yaml"]["scrape_configs"] == []  # No duplicate scraping alongside Alloy.
    datasources = {d["uid"] for d in values["datasources.yaml"]["datasources"]}
    assert datasources == {"prometheus", "tempo", "loki", "pyroscope", "benchmark-results"}
    for path in ROOT.glob("*.json"):
        dashboard = json.loads(path.read_text())
        assert len({p["id"] for p in dashboard["panels"]}) == len(dashboard["panels"])
        assert all(p["datasource"]["uid"] in datasources for p in dashboard["panels"] if "datasource" in p)
    dashboard = json.loads((ROOT / "overview.json").read_text())
    assert dashboard["graphTooltip"] == 2
    panels = [child for panel in dashboard["panels"] for child in [panel, *panel.get("panels", [])]]
    assert any(p.get("datasource", {}).get("uid") == "tempo" for p in panels)
    for panel in panels:
        grid = panel["gridPos"]
        assert grid["x"] >= 0 and grid["y"] >= 0 and grid["h"] > 0
        assert 0 < grid["w"] <= 24 and grid["x"] + grid["w"] <= 24
        if panel["type"] == "timeseries":
            assert grid["w"] in {12, 24}
    assert {json.loads(p.read_text())["uid"] for p in ROOT.glob("*.json")} == {"perf-run", "perf-runs"}
    assert len({p["id"] for p in panels}) == len(panels)
    for path in (ROOT / "targets").glob("*.json"):
        assert json.loads(path.read_text()) == []  # No fictitious inference/GPU/profile endpoints.
