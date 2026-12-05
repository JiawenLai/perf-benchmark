"""Generated workbench runs use the same offline corpus and real request path as file-based runs."""
import json
from pathlib import Path
import sqlite3

from aiohttp import web
from aiohttp.test_utils import TestServer
import pyarrow.parquet as pq
import pytest
from tokenizers.pre_tokenizers import Whitespace
from transformers import AutoTokenizer
import yaml

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.launch_record import PUBLIC_LAUNCH_FILE
from perf_benchmark.app.main import run_config
from perf_benchmark.app.task_records import write_record
from perf_benchmark.app.workbench_prefix import DATA_FILE, prepare, validate_generation


EXAMPLES = Path("examples/workbench")
GENERATE = "/generate_dataset/"


@pytest.fixture
def workspace(tmp_path, monkeypatch, synthetic_tokenizer_path):
    monkeypatch.setattr(presets, "WORK", tmp_path)
    path = tmp_path / "tokenizer" / "fixture"
    tokenizer = AutoTokenizer.from_pretrained(synthetic_tokenizer_path, local_files_only=True)
    tokenizer.backend_tokenizer.pre_tokenizer = Whitespace()
    tokenizer.chat_template = Path("examples/scenarios/fixtures/tokenizer/chat_template.jinja").read_text()
    tokenizer.save_pretrained(path)
    return tmp_path


def random_config():
    return {
        "generate_dataset": {
            "mode": "random", "model": {"path": "fixture", "context_tokens": 128},
            "sessions": 2, "turns": 3, "first_input_tokens": 16, "input_growth_tokens": 12,
            "output_tokens": 3, "system_prompt": "private system", "user_prompt": "private user",
            "seed": 2026, "output_policy": "fixed",
        },
        "pipeline": {
            "loader": {"plugin": "hf-datasets", "settings": {"dataset": "parquet", "data_files": DATA_FILE}},
            "normalization": {"plugin": "openai-messages", "settings": {"multi_turn": True}},
            "executor": {"plugin": "openai-chat"},
        },
    }


def test_random_preparation_writes_grouped_exact_chat_snapshots(workspace):
    config = random_config()
    prepare(config, workspace, workspace / "tokenizer")
    assert "generate_dataset" not in config
    parquet = config["pipeline"]["loader"]["settings"]["data_files"]
    rows = pq.read_table(parquet).to_pylist()
    assert [row["token_name"] for row in rows] == ["session-00000000"] * 3 + ["session-00000001"] * 3
    assert [row["input_tokens"] for row in rows] == [16, 28, 40] * 2
    assert [row["requested_output_tokens"] for row in rows] == [3] * 6
    messages = [json.loads(row["messages"]) for row in rows]
    assert [m["role"] for m in messages[0]] == ["system", "user"]
    assert messages[0][0]["content"] == "private system"
    assert messages[0][1]["content"].startswith("private user")
    assert messages[1][:-2] == messages[0]
    assert [m["role"] for m in messages[1][-2:]] == ["assistant", "user"]
    assert messages[2][:-2] == messages[1]


@pytest.mark.parametrize(("changes", "reason"), [
    ({"first_input_tokens": 2}, "首轮"),
    ({"input_growth_tokens": 1}, "增量"),
    ({"model": {"path": "fixture", "context_tokens": 42}}, "上下文"),
    ({"model": {"path": "..", "context_tokens": 128}}, "tokenizer"),
    ({"sessions": 400000}, "1048576"),
    ({"first_input_tokens": 1048577, "model": {"path": "fixture", "context_tokens": 3000000}}, "1048576"),
])
def test_random_preflight_rejects_invalid_shape_before_creating_task_data(workspace, changes, reason):
    config = random_config()
    config["generate_dataset"].update(changes)
    with pytest.raises(ValueError, match=reason):
        validate_generation(config, workspace / "tokenizer")
    assert not (workspace / DATA_FILE).exists()


async def render(name, values=None, **generation):
    path = EXAMPLES / f"{name}.yaml"
    assert path.read_bytes() == (presets.BUNDLED_TEMPLATES / path.name).read_bytes()
    template = presets.read_template(path)
    parameters = {
        presets.BASE_URL: "http://127.0.0.1:8000", presets.MODEL: "fixture", GENERATE + "model/path": "fixture",
        **{GENERATE + key: value for key, value in generation.items()}, **(values or {}),
    }
    return yaml.safe_load((await presets.launch_yaml(template, parameters))[0])


async def test_single_turn_has_independent_exact_token_inputs(workspace):
    name = "05-random-single"
    template = presets.read_template(EXAMPLES / f"{name}.yaml")
    assert not any("prefix" in key for key in template.fields)
    config = await render(name, sessions=2)
    prepare(config, workspace, workspace / "tokenizer")
    rows = pq.read_table(workspace / DATA_FILE).to_pylist()
    assert len(rows) == 2
    assert all(len(row["prompt"]) == row["input_tokens"] == 4096 and row["requested_output_tokens"] == 1024 for row in rows)
    assert rows[0]["prompt"] != rows[1]["prompt"]


async def test_generated_prefix_lengths_match_prewarmed_ids(workspace):
    config = await render("07-shared-prefix-warmup", input=32, output_tokens=4, shared_prefix_tokens=17,
                          sessions=6, prefix_groups=2)
    warmup = config["application"]["preparation"]["cache_warmup"]
    assert "gpu_count" not in config["application"].get("conditions", {})
    assert (warmup["source"], warmup["tokens"], warmup["max_requests"]) == ("token_prefix", 17, 2)
    assert (warmup["concurrency"], warmup["repeats"]) == (2, 2)
    assert config["pipeline"]["executor"]["settings"]["cache_isolation"] == "salt"
    assert config["pipeline"]["scheduler"]["settings"]["max_concurrency"] == 2
    prepare(config, workspace, workspace / "tokenizer")
    rows = pq.read_table(workspace / DATA_FILE).to_pylist()
    assert len(rows) == 6 and all(len(row["prompt"]) == 32 for row in rows)
    prefixes = [row["prompt"][:17] for row in rows]
    assert prefixes[0] != prefixes[1] and prefixes == prefixes[:2] * 3


async def test_generated_chat_managed_run_sends_complete_history_and_keeps_prompt_private(workspace):
    sent = []

    async def completion(request):
        body = await request.json()
        sent.append(body)
        return web.json_response({"choices": [{"message": {"role": "assistant", "content": "live answer"}}],
                                  "usage": {"prompt_tokens": 16, "completion_tokens": 3}})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", completion)
    identifier = "run-" + "a" * 32
    name = "本地随机多轮"
    directory = workspace / "runs" / identifier
    directory.mkdir(parents=True)
    write_record(directory, {"id": identifier, "name": name, "status": "running"})
    database = directory / "results.sqlite"
    path = directory / ".launch.yaml"
    async with TestServer(app) as service:
        config = await render("06-random-multiturn", {presets.BASE_URL: str(service.make_url("/"))},
                              sessions=2, turns=2, first_input_tokens=16, input_growth_tokens=12, output_tokens=3,
                              system_prompt="private system", user_prompt="private user")
        assert config["seed"] == config["generate_dataset"]["seed"] == 2026
        # Keep the test independent of the OTLP collector and use the non-streaming mock endpoint.
        config.pop("observation", None)
        config["pipeline"]["executor"]["settings"]["stream"] = False
        path.write_text(yaml.safe_dump(config))
        assert await run_config(path, database, task_id=identifier, task_name=name) == 0
    assert not path.exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT session_count, turn_count, succeeded_turns FROM trials").fetchone() == (2, 4, 4)
        assert connection.execute("SELECT ordinal, count(*) FROM turns GROUP BY ordinal ORDER BY ordinal").fetchall() == [(0, 2), (1, 2)]
    assert len(sent) == 4
    first = [r["messages"] for r in sent if len(r["messages"]) == 2]
    followups = [r["messages"] for r in sent if len(r["messages"]) == 4]
    assert len(first) == len(followups) == 2
    for messages in followups:
        assert messages[:2] in first and [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
        assert messages[-2]["content"] != "live answer"
        assert messages[-1]["content"].startswith("private user")
    assert all(request["max_tokens"] == 3 and request["ignore_eos"] for request in sent)
    public = (directory / PUBLIC_LAUNCH_FILE).read_text()
    assert all(private not in public for private in ("private system", "private user", str(workspace)))
    assert yaml.safe_load(public)["generate_dataset"] == {
        "mode": "random", "sessions": 2, "turns": 2, "first_input_tokens": 16, "input_growth_tokens": 12,
        "output_tokens": 3, "output_policy": "fixed", "seed": 2026, "model": {"context_tokens": 32768},
    }
