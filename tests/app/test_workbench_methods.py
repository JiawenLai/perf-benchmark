"""Registered dataset methods must resolve to native scheduler configurations."""

import json
from pathlib import Path
import sqlite3

from aiohttp import web
from aiohttp.test_utils import TestServer
import pytest
import yaml

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.main import run_config
from perf_benchmark.app.workbench_dataset_catalog import DatasetCatalog
from perf_benchmark.plugins import create_registry


METHODS = (
    "01-fixed-concurrency",
    "02-concurrency-sweep",
    "03-request-rate",
    "04-slo-search",
)
EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "workbench"


def resolved(method, adapter, options=None, fields=None):
    template = presets.read_template(EXAMPLES / f"{method}.yaml", adapter=adapter, options=options)
    inputs = {presets.BASE_URL: "http://127.0.0.1:18080", **(fields or {})}
    presets._bind_parameters(template, inputs)
    scheduler = template.config["pipeline"]["scheduler"]
    native = create_registry().bind("scheduler", scheduler["plugin"], scheduler["settings"])
    if "sweep" in scheduler["settings"]:
        assert native.settings["repetitions"] == 1
    else:
        assert "repetitions" not in scheduler["settings"]
    return template


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("adapter,multi", [
    ("gsm8k", False), ("swebench_verified", False), ("openai-messages", True),
    ("sharegpt", True), ("mooncake_hf", True),
])
def test_method_default_uses_the_adapters_native_replay(method, adapter, multi):
    path = EXAMPLES / f"{method}.yaml"
    assert path.read_bytes() == (presets.BUNDLED_TEMPLATES / path.name).read_bytes()
    template = resolved(method, adapter)
    pipeline = template.config["pipeline"]
    clock = "open" if method == "03-request-rate" else "closed"
    scope = "session" if multi else "turn"
    assert pipeline["scheduler"]["plugin"] == f"{scope}-{clock}-loop"
    assert pipeline["normalization"]["settings"].get("multi_turn") is (
        True if adapter in {"openai-messages", "sharegpt"} else None
    )
    assert ("session_rate" in pipeline["scheduler"]["settings"]) == (multi and clock == "open")
    assert "hooks" not in template.config and template.config["seed"] == 2026
    assert template.group == "dataset"


def test_fixed_timing_inspection_and_cache_warmup_are_independent():
    path = METHODS[0]
    once = resolved(path, "openai-messages")
    assert "stop" not in once.config["pipeline"]["scheduler"]["settings"]
    assert "on_exhausted" not in once.config["pipeline"]["scheduler"]["settings"]
    assert "application" not in once.config
    timed = resolved(path, "openai-messages", {"stop": "duration", "connection": "request"}, {
        presets.SCHEDULER + "stop/duration_s": "7d",
    })
    pipeline = timed.config["pipeline"]
    settings = pipeline["scheduler"]["settings"]
    assert settings["stop"] == {"duration_s": 604800} and settings["on_exhausted"] == "cycle"
    assert pipeline["executor"]["settings"]["connection_scope"] == "request"
    assert not {"retry", "cancel"} & settings.keys()
    assert "body_store" not in pipeline["saver"]["settings"]
    assert pipeline["exporter"]["plugins"] == [{"plugin": "html"}]
    warmed = resolved(path, "mooncake_hf", {"warmup": "first_turns"})
    preparation = warmed.config["application"]["preparation"]
    assert (preparation["adapter"], preparation["exclusive"]) == ("vllm", True)
    assert preparation["cache_warmup"] == {"source": "first_turns", "sessions": 1}
    assert warmed.config["pipeline"]["executor"]["settings"]["cache_isolation"] == "salt"
    single = resolved(path, "sharegpt", {"replay": "single"})
    assert "warmup" not in single.controls
    assert single.config["pipeline"]["scheduler"]["plugin"] == "turn-closed-loop"


def test_sweep_uses_one_count_or_distinct_counts_without_changing_sessions():
    method = METHODS[1]
    common = resolved(method, "openqa")
    settings = common.config["pipeline"]["scheduler"]["settings"]
    assert isinstance(settings["stop"]["session_count"], int)
    detailed = resolved(method, "sharegpt", {"stop": "per_tier", "pareto": "enabled"}, {
        presets.SCHEDULER + "sweep/values": [1, 4], presets.SCHEDULER + "stop/session_count": [20, 80],
        "/application/conditions/gpu_count": 2,
    })
    settings = detailed.config["pipeline"]["scheduler"]["settings"]
    assert settings["max_active_sessions"] == settings["sweep"]["values"] == [1, 4]
    assert settings["stop"]["session_count"] == [20, 80]
    assert {"slo", "nextn", "acceptance_rate"} <= settings["sweep"].keys()
    assert detailed.config["application"]["conditions"]["gpu_count"] == 2


def test_rate_scan_and_search_keep_their_units_and_sample_requirements():
    rate = resolved(METHODS[2], "openai-messages", {"rate_mode": "sweep", "stop": "count", "tier_count": "per_tier"}, {
        presets.SCHEDULER + "sweep/values": [0.5, 4], presets.SCHEDULER + "stop/session_count": [4, 12],
    })
    settings = rate.config["pipeline"]["scheduler"]["settings"]
    assert "request_rate" not in settings and settings["session_rate"] > 0
    assert settings["sweep"] == {"axis": "request_rate", "values": [0.5, 4]}
    assert settings["stop"] == {"session_count": [4, 12]}
    search = resolved(METHODS[3], "sharegpt", fields={presets.SCHEDULER + "sweep/search/max": 24})
    settings = search.config["pipeline"]["scheduler"]["settings"]
    sweep = settings["sweep"]
    assert sweep["search"]["min"] == sweep["search"]["initial"] == 1
    assert settings["max_active_sessions"] == sweep["search"]["max"] == 24
    assert settings["stop"]["session_count"] >= sweep["slo"]["min_samples"] + 24
    assert [(r["metric"], r["statistic"], r["value"]) for r in sweep["slo"]["rules"]] == [
        ("ttft", "p90", 10), ("tpot", "am", 30),
    ]


async def test_ordered_openqa_rows_share_one_session_and_run_in_turn_order(tmp_path, monkeypatch):
    monkeypatch.setattr(presets, "WORK", tmp_path)
    for method in METHODS:
        assert resolved(method, "openqa").controls["replay"]["value"] == "single"
        grouped = resolved(method, "openqa", {"replay": "native"})
        assert grouped.config["pipeline"]["scheduler"]["plugin"].startswith("session-")
    first = json.loads((EXAMPLES.parent / "data" / "openqa-sample.jsonl").read_text())
    rows = [
        {**first, "id": "calendar", "turn_id": "two-weeks", "turn_ordinal": 1,
         "question": "And in two weeks?", "chatgpt_answers": ["Fourteen."], "input_tokens": 4, "output_tokens": 1},
        {**first, "id": "calendar", "turn_id": "one-week", "turn_ordinal": 0, "input_tokens": 7, "output_tokens": 1},
    ]
    asset = tmp_path / "datasets" / "quiz"
    asset.mkdir(parents=True)
    (asset / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    catalog = DatasetCatalog(tmp_path, asset.parent)
    item = catalog.save({
        "asset": "quiz", "display_name": "日历", "normalization": {"plugin": "openqa"},
        "default_source": "quiz", "sources": {"quiz": {"dataset": "json", "data_files": "rows.jsonl", "split": "train"}},
    })
    sent = []

    async def answer(request):
        sent.append((await request.json())["messages"][0]["content"])
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "OK"}}],
                                  "usage": {"prompt_tokens": 7, "completion_tokens": 1}})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", answer)
    database = tmp_path / "result.sqlite"
    async with TestServer(app) as server:
        template = presets.read_template(EXAMPLES / f"{METHODS[0]}.yaml", adapter="openqa", options={"replay": "native"})
        rendered, _ = await presets.launch_yaml(template, {presets.BASE_URL: str(server.make_url("")), presets.MODEL: "mock"},
                                                 catalog=catalog, selection={"id": item["id"], "revision": item["revision"]})
        config = yaml.safe_load(rendered)
        config["observation"] = {"enabled": False}
        config["pipeline"]["executor"]["settings"]["stream"] = False
        path = tmp_path / "ordered.yaml"
        path.write_text(yaml.safe_dump(config))
        assert await run_config(path, database) == 0
    assert sent == [first["question"], "And in two weeks?"]
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT session_count, turn_count, succeeded_turns FROM trials").fetchone() == (1, 2, 2)
