"""Generated workbench runs use the same offline corpus and real request path as file-based runs."""
from collections import Counter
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

from benchmarks.cache_warmup_mock import StatefulCacheMock
from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.launch_record import LAUNCH_FILE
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
    parquet = Path(config["pipeline"]["loader"]["settings"]["data_files"])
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


async def render(name, values=None, *, options=None, **generation):
    path = EXAMPLES / f"{name}.yaml"
    assert path.read_bytes() == (presets.BUNDLED_TEMPLATES / path.name).read_bytes()
    template = presets.read_template(path, options=options)
    parameters = {
        presets.BASE_URL: "http://127.0.0.1:8000", presets.MODEL: "fixture", GENERATE + "model/path": "fixture",
        **{GENERATE + key: value for key, value in generation.items()}, **(values or {}),
    }
    return yaml.safe_load((await presets.launch_yaml(template, parameters))[0])


@pytest.mark.parametrize(("protocol", "executor"), [("chat", "openai-chat"), ("responses", "openai-responses")])
async def test_single_turn_has_independent_message_inputs(workspace, protocol, executor):
    name = "05-random-single"
    template = presets.read_template(EXAMPLES / f"{name}.yaml")
    assert not any("prefix" in key for key in template.fields)
    config = await render(name, options={"protocol": protocol}, sessions=2)
    assert config["pipeline"]["executor"]["plugin"] == executor
    prepare(config, workspace, workspace / "tokenizer")
    rows = pq.read_table(workspace / DATA_FILE).to_pylist()
    assert len(rows) == 2
    assert all(row["input_tokens"] == 4096 and row["requested_output_tokens"] == 1024 for row in rows)
    messages = [json.loads(row["messages"]) for row in rows]
    assert all(len(row) == 1 and row[0]["role"] == "user" for row in messages)
    assert messages[0] != messages[1]


async def test_generated_messages_group_shared_prefixes(workspace):
    config = await render("07-shared-prefix-warmup", first_input_tokens=32, output_tokens=4, shared_prefix_tokens=17,
                          sessions=6, prefix_groups=2)
    warmup = config["application"]["preparation"]["cache_warmup"]
    assert "gpu_count" not in config["application"].get("conditions", {})
    assert (warmup["source"], warmup["sessions"]) == ("first_turns", 2)
    assert (warmup["concurrency"], warmup["repeats"]) == (2, 2)
    assert config["pipeline"]["executor"]["settings"]["cache_isolation"] == "salt"
    assert config["pipeline"]["scheduler"]["settings"]["max_concurrency"] == 8
    prepare(config, workspace, workspace / "tokenizer")
    rows = pq.read_table(workspace / DATA_FILE).to_pylist()
    assert len(rows) == 6 and all(row["input_tokens"] == 32 for row in rows)
    messages = [json.loads(row["messages"])[0]["content"] for row in rows]
    prefixes = [text.split()[:17] for text in messages]
    assert prefixes[0] != prefixes[1] and prefixes == prefixes[:2] * 3


def model_reply(body_field, input_tokens, output_tokens):
    if body_field == "input":
        return web.json_response({
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "live answer"}]}],
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        })
    return web.json_response({"choices": [{"message": {"role": "assistant", "content": "live answer"}}],
                              "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens}})


PROTOCOLS = [
    ("chat", "/v1/chat/completions", "messages"),
    ("responses", "/v1/responses", "input"),
]


@pytest.mark.parametrize(("protocol", "route", "body_field"), PROTOCOLS)
async def test_shared_message_prefix_warmup_precedes_formal_requests(
    workspace, private_sealing_root, protocol, route, body_field,
):
    sent = []

    async def completion(request):
        sent.append(await request.json())
        return model_reply(body_field, 32, 4)

    app = web.Application()
    app.router.add_post(route, completion)

    async def models(_request):
        return web.json_response({"data": [{"id": "fixture"}]})

    app.router.add_get("/v1/models", models)
    identifier = "run-" + "c" * 32
    directory = workspace / "runs" / identifier
    directory.mkdir(parents=True)
    name = "模拟业务共享前缀"
    write_record(directory, {"id": identifier, "name": name, "status": "running"})
    launch = directory / ".launch.yaml"
    database = directory / "results.sqlite"
    async with TestServer(app) as service:
        config = await render("07-shared-prefix-warmup", {presets.BASE_URL: str(service.make_url("/"))},
                              options={"protocol": protocol}, first_input_tokens=32, output_tokens=4,
                              shared_prefix_tokens=17, sessions=6, prefix_groups=2)
        config.pop("observation", None)
        config["pipeline"]["executor"]["settings"]["stream"] = False
        launch.write_text(yaml.safe_dump(config))
        assert await run_config(launch, database, task_id=identifier, task_name=name) == 0

    warmed = Counter(body[body_field][0]["content"] for body in sent[:4])
    formal_contents = [body[body_field][0]["content"] for body in sent[4:]]
    assert len(formal_contents) == 6 and len(set(formal_contents)) == 6
    assert len(warmed) == 2 and set(warmed.values()) == {2} and warmed.keys() <= set(formal_contents)
    assert len({body["cache_salt"] for body in sent}) == 1
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT turn_count, succeeded_turns FROM trials").fetchone() == (6, 6)


async def tokenid_calibration_config(values=None):
    config = await render("07-shared-prefix-warmup", values, first_input_tokens=32, output_tokens=4,
                          shared_prefix_tokens=17, sessions=6, prefix_groups=2)
    recipe = config["generate_dataset"]
    recipe.update(mode="tokenid", tokenize_prompt=True, input=recipe.pop("first_input_tokens"))
    config["pipeline"]["normalization"] = {"plugin": "tokenize-prompt"}
    config["pipeline"]["executor"]["plugin"] = "openai-completions"
    return config


async def test_generated_prefix_warmup_shorthand_runs_before_formal_traffic(workspace, private_sealing_root):
    mock = StatefulCacheMock()
    identifier = "run-" + "b" * 32
    name = "自动共享前缀预热"
    directory = workspace / "runs" / identifier
    directory.mkdir(parents=True)
    write_record(directory, {"id": identifier, "name": name, "status": "running"})
    database = directory / "results.sqlite"
    launch = directory / ".launch.yaml"

    async with mock.listen() as (base_url, _):
        config = await tokenid_calibration_config({presets.BASE_URL: base_url, presets.MODEL: "mock"})
        config.pop("observation", None)
        recipe = config["generate_dataset"]
        recipe.pop("shared_prefix_tokens")
        recipe["shared_prefix_ratio"] = "75%"
        config["application"]["preparation"]["cache_warmup"] = {"repeats": 2}
        config["pipeline"]["scheduler"]["settings"]["max_concurrency"] = 5
        scenario = workspace / "prefix.yaml"
        scenario.write_text(yaml.safe_dump(config))

        rendered, _ = await presets.launch_yaml(presets.read_template(scenario), {})
        effective = yaml.safe_load(rendered)
        assert effective["application"]["preparation"]["cache_warmup"] == {
            "source": "token_prefix", "tokens": 24, "max_requests": 2, "repeats": 2,
        }
        assert effective["pipeline"]["scheduler"]["settings"]["max_concurrency"] == 5
        launch.write_text(rendered)
        assert await run_config(launch, database, task_id=identifier, task_name=name) == 0

    warmup, formal = mock.requests[:4], mock.requests[4:]
    assert len(formal) == 6
    assert all(len(item.body["prompt"]) == 32 and item.body["max_tokens"] == 4 for item in formal)
    prefixes = {tuple(item.body["prompt"][:24]) for item in formal}
    assert len(prefixes) == 2
    assert Counter(tuple(item.body["prompt"]) for item in warmup) == {prefix: 2 for prefix in prefixes}
    assert all(item.body["max_tokens"] == 1 for item in warmup)


async def test_explicit_generated_prefix_warmup_preserves_values_and_requires_its_own_limit(workspace):
    config = await tokenid_calibration_config()
    declared = {"source": "token_prefix", "tokens": 9, "max_requests": 3, "sessions": 1, "repeats": 1}
    config["application"]["preparation"]["cache_warmup"] = declared
    path = workspace / "prefix.yaml"
    path.write_text(yaml.safe_dump(config))
    rendered = yaml.safe_load((await presets.launch_yaml(presets.read_template(path), {}))[0])
    assert rendered["application"]["preparation"]["cache_warmup"] == declared

    declared.pop("max_requests")
    path.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="服务预热参数无效"):
        await presets.launch_yaml(presets.read_template(path), {})


async def test_generated_prefix_warmup_shorthand_requires_a_shared_prefix(workspace):
    config = await tokenid_calibration_config()
    config["generate_dataset"]["shared_prefix_tokens"] = 0
    config["application"]["preparation"]["cache_warmup"] = {"repeats": 2}
    with pytest.raises(ValueError, match="大于 0 的共享前缀长度"):
        validate_generation(config, workspace / "tokenizer")


@pytest.mark.parametrize(("protocol", "route", "body_field", "output_override"), [
    (*PROTOCOLS[0], None), (*PROTOCOLS[1], None), (*PROTOCOLS[1], 8),
])
async def test_generated_chat_managed_run_replays_the_same_prompt_history(
    workspace, protocol, route, body_field, output_override, monkeypatch,
):
    sent = []

    async def completion(request):
        body = await request.json()
        sent.append(body)
        return model_reply(body_field, 16, 3)

    app = web.Application()
    app.router.add_post(route, completion)
    identifier = "run-" + "a" * 32
    name = "本地随机多轮"
    directory = workspace / "runs" / identifier
    directory.mkdir(parents=True)
    write_record(directory, {"id": identifier, "name": name, "status": "running"})
    database = directory / "results.sqlite"
    path = directory / ".launch.yaml"
    async with TestServer(app) as service:
        config = await render("06-random-multiturn", {presets.BASE_URL: str(service.make_url("/"))},
                              options={"protocol": protocol},
                              sessions=2, turns=2, first_input_tokens=16, input_growth_tokens=12, output_tokens=3,
                              system_prompt="private system", user_prompt="private user")
        assert config["seed"] == config["generate_dataset"]["seed"] == 2026
        # Keep the test independent of the OTLP collector and use the non-streaming mock endpoint.
        config.pop("observation", None)
        config["pipeline"]["executor"]["settings"]["stream"] = False
        if output_override is not None:
            config["hooks"] = {"events": {"trial.before_start": [
                {"hook": "request-parameters", "settings": {"parameters": {"max_output_tokens": output_override}}},
            ]}}
        path.write_text(yaml.safe_dump(config))
        assert await run_config(path, database, task_id=identifier, task_name=name) == 0
        replay = workspace / "launch.yaml"
        replay.write_bytes((directory / LAUNCH_FILE).read_bytes())
        original = sent[:]
        with monkeypatch.context() as replay_environment:
            replay_environment.setattr(presets, "WORK", workspace / "other-installation")
            assert await run_config(replay) == 0
        assert Counter(json.dumps(body, sort_keys=True) for body in sent[len(original):]) == Counter(
            json.dumps(body, sort_keys=True) for body in original
        )
        sent = original
    assert not path.exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT session_count, turn_count, succeeded_turns FROM trials").fetchone() == (2, 4, 4)
        assert connection.execute("SELECT ordinal, count(*) FROM turns GROUP BY ordinal ORDER BY ordinal").fetchall() == [(0, 2), (1, 2)]
    assert len(sent) == 4
    first = [r[body_field] for r in sent if len(r[body_field]) == 2]
    followups = [r[body_field] for r in sent if len(r[body_field]) == 4]
    assert len(first) == len(followups) == 2
    for messages in followups:
        assert messages[:2] in first and [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
        assert messages[-2]["content"] != "live answer"
        assert messages[-1]["content"].startswith("private user")
    if protocol == "chat":
        assert all(request["max_tokens"] == 3 and request["ignore_eos"] for request in sent)
    else:
        assert all(request["max_output_tokens"] == (output_override or 3) and "ignore_eos" not in request
                   for request in sent)
    snapshot = yaml.safe_load((directory / LAUNCH_FILE).read_text())
    assert snapshot["generate_dataset"] == config["generate_dataset"]
    assert snapshot["generate_dataset"]["seed"] == 2026
    assert snapshot["generate_dataset"]["system_prompt"] == "private system"
    assert snapshot["generate_dataset"]["user_prompt"] == "private user"
