"""Design projections preserve result identity and keep launch credentials private."""

import json
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
import pytest
import yaml

from perf_benchmark.app.results import create_app
from perf_benchmark.app.results.service import SERVICE


async def test_launch_preview_is_allowlisted_and_contains_no_credentials(tmp_path):
    configs = tmp_path / "configs"
    configs.mkdir()
    source = {
        "application": {"preparation": {"cache_warmup": {
            "source": "token_prefix", "tokens": 128, "max_requests": 50,
            "sessions": 4, "unknown": "PRIVATE",
        }}},
        "hooks": {"events": {"trial.before_start": [{"hook": "request-parameters",
            "settings": {"parameters": {"secret": "PRIVATE"}}}]}},
        "pipeline": {
            "executor": {"plugin": "openai-chat", "settings": {
                "model": "fixture-model", "base_url": "https://user:password@host/v1?token=PRIVATE",
                "api_key": "sk-PRIVATE123456", "headers": {"Authorization": "Bearer PRIVATE"}}},
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "json", "split": "train", "data_files": "PRIVATE.jsonl"}},
            "normalization": {"plugin": "openqa", "settings": {"tokenizer_path": "PRIVATE"}},
            "scheduler": {"plugin": "turn-closed-loop", "settings": {
                "max_concurrency": 4, "stop": {"session_count": 8}, "load": {"ramp_up_s": 0, "hold_s": 20}}},
        },
    }
    path = configs / "run.yaml"
    path.write_text(yaml.safe_dump(source))
    original = path.read_bytes()
    async with TestClient(TestServer(create_app(tmp_path, config_root=configs))) as client:
        response = await client.get("/api/control/config?name=run.yaml")
        assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
        data = await response.json()
        values = {row["field"]: row["value"] for row in data["items"]}
        assert data["config"] == "run.yaml"
        assert values["model"] == "fixture-model" and values["protocol"] == "openai-chat"
        assert values["dataset"] == "json" and values["max_concurrency"] == 4
        assert values["session_count"] == 8 and values["ramp_up_s"] == 0
        assert {key: value for key, value in values.items() if key.startswith("cache_warmup_")} == {
            "cache_warmup_source": "token_prefix", "cache_warmup_tokens": 128,
            "cache_warmup_max_requests": 50, "cache_warmup_sessions": 4,
        }
        assert "PRIVATE" not in json.dumps(data) and "password" not in json.dumps(data)
        assert (await (await client.get("/api/control/jobs")).json())["jobs"] == []
    assert path.read_bytes() == original


def test_launch_preview_only_displays_safe_warmup_scalars(tmp_path):
    from perf_benchmark.app.control_config import config_summary

    path = tmp_path / "preview.yaml"

    def preview(cache_warmup):
        path.write_text(yaml.safe_dump({"pipeline": {}, "application": {"preparation": {"cache_warmup": cache_warmup}}}))
        return {row["field"]: row["value"] for row in config_summary(path)["items"]
                if row["field"].startswith("cache_warmup_")}

    assert preview({"source": "first_turns", "sessions": 6}) == {
        "cache_warmup_source": "first_turns", "cache_warmup_sessions": 6,
    }
    assert preview({"source": "unrecognized secret", "sessions": 3}) == {}
    assert preview({"source": "first_turns", "sessions": "arbitrary string"}) == {"cache_warmup_source": "first_turns"}
    assert preview({"source": "first_turns", "sessions": 10**400}) == {"cache_warmup_source": "first_turns"}
    assert preview(["PRIVATE"]) == {}


def test_fixed_template_preview_preserves_point_lists_and_hides_editable_values():
    from perf_benchmark.app.control_config import summary_items

    settings = {"sweep": {"axis": "max_concurrency", "values": "<| INT[] |>"},
                "max_active_sessions": [2, 4], "stop": {"session_count": [10, 20]}}
    raw = {"pipeline": {"scheduler": {"settings": settings}}, "generate_dataset": {"input": 262144}}
    def fixed():
        return {item["field"]: item["value"] for item in summary_items(raw, fixed_only=True)}

    assert fixed() == {"max_active_sessions": "2, 4", "session_count": "10, 20",
                       "sweep_axis": "max_concurrency", "generated_input": 262144}
    settings["stop"]["session_count"] = [1, "private"]
    assert "session_count" not in fixed()


@pytest.mark.parametrize("contents", ["pipeline: [sk-PRIVATE123456", "pipeline: 8", "[]", "!!python/object:PRIVATE {}"])
async def test_preview_parser_errors_do_not_echo_yaml(tmp_path, contents):
    (tmp_path / "bad.yaml").write_text(contents)
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        response = await client.get("/api/control/config?name=bad.yaml")
        assert response.status == 400
        assert await response.text() == "cannot read config summary"


async def test_preview_rejects_escape_and_hides_secret_in_display_fields(tmp_path):
    configs = tmp_path / "configs"
    configs.mkdir()
    (tmp_path / "outside.yaml").write_text("pipeline: {}")
    (configs / "link.yaml").symlink_to(tmp_path / "outside.yaml")
    (configs / "secret.yaml").write_text(yaml.safe_dump({"pipeline": {
        "executor": {"plugin": "openai-chat", "settings": {"model": "Bearer PRIVATE"}},
        "loader": {"settings": {"dataset": "https://host/private?key=PRIVATE"}},
    }}))
    async with TestClient(TestServer(create_app(tmp_path, config_root=configs))) as client:
        for name in ("../outside.yaml", "link.yaml", "missing.yaml"):
            response = await client.get("/api/control/config", params={"name": name})
            assert response.status == 400
        for query in ("", "?name=", "?name=secret.yaml&raw=1"):
            assert (await client.get("/api/control/config" + query)).status == 400
        body = await (await client.get("/api/control/config?name=secret.yaml")).json()
        assert "PRIVATE" not in json.dumps(body)
        assert all(row["value"] is None for row in body["items"] if row["field"] in {"model", "dataset"})
    async with TestClient(TestServer(create_app(tmp_path))) as client:
        assert (await client.get("/api/control/config?name=secret.yaml")).status == 404


async def test_comparison_options_use_the_selected_identity_and_statistic_metadata(tmp_path, monkeypatch):
    calls = []
    trial = {"trial_id": "t1", "parameters": {}, "load_profile": {}, "metadata": {}}

    def points(run_id, *, scope, scope_id, window):
        calls.append((run_id, scope, scope_id, window))
        return {"ttft": {"unit": "s", "availability": "available", "formula_version": "test", "statistics": {"p99": 123},
                         "statistic_metadata": {"p99": {"unit": "s", "availability": "unavailable", "unavailable_reason": "non_streaming_response"}}}}

    reader = SimpleNamespace(
        run_record=lambda _: SimpleNamespace(status="succeeded"),
        measurements=lambda *a, **k: {"evidence": {"conditions": {"model": {"value": "PRIVATE", "status": "observed"}}}},
        trials=lambda _: [trial],
        metric_windows=lambda *a, **k: [
            {"window": window, "availability": "available", "unavailable_reason": None}
            for window in ("overall", "hold", "timeline:0")],
        metric_points=points,
    )
    app = create_app(tmp_path)
    monkeypatch.setattr(app[SERVICE].catalog, "reader", lambda _: reader)
    async with TestClient(TestServer(app)) as client:
        response = await client.get("/api/runs/run/comparison-options?trial=t1&window=hold")
        assert response.status == 200
        body = await response.json()
        assert body["items"] == [{"metric": "ttft", "statistic": "p99", "unit": "s", "availability": "unavailable", "reason": "non_streaming_response"}]
        assert calls == [("run", "trial", "t1", "hold")]
        assert [row["window"] for row in body["windows"]] == ["overall", "hold"]
        assert {row["name"] for row in body["conditions"]} == {
            "model", "source_identity", "effective_generation", "effective_load", "cache_warmup_policy",
        }
        assert "PRIVATE" not in json.dumps(body) and "123" not in json.dumps(body)
        assert (await client.get("/api/runs/run/comparison-options?trial=other")).status == 404
        assert (await client.get("/api/runs/run/comparison-options?raw=1")).status == 400
        await client.get("/api/runs/run/comparison-options?window=overall")
        assert calls[-1] == ("run", "run", "run", "overall")
