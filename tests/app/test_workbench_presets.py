import asyncio
import json
from pathlib import Path
import shutil
import sys

import pytest
import yaml
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from perf_benchmark.app import workbench_presets as presets
from perf_benchmark.app.control import RunControl
from perf_benchmark.app.results import create_app
from perf_benchmark.app.workbench_dataset_catalog import DatasetCatalog

DIRECTORY = Path("examples/workbench")
METHOD_NAMES = (
    "01-fixed-concurrency", "02-concurrency-sweep", "03-request-rate", "04-slo-search",
    "05-random-single", "06-random-multiturn", "07-shared-prefix-warmup",
)
TEMPLATES = [DIRECTORY / f"{name}.yaml" for name in METHOD_NAMES]
FIXED_TEMPLATE, SWEEP_TEMPLATE, RATE_TEMPLATE, SEARCH_TEMPLATE, RANDOM_TEMPLATE, _, WARMUP_TEMPLATE = TEMPLATES
CUSTOM_TEMPLATE = Path(__file__).resolve().parents[1] / "fixtures" / "workbench" / "editable-sweep.yaml"
INSPECT = {"inspection": "enabled"}
FIRST_TURNS = {"stop": "count", "warmup": "first_turns"}
ANSWERS = dict(base_url="http://inference:8000", model="chat", api_key="", data_files="requests.jsonl",
               engines="https://inference:9443/prom/metrics", gpu=["http://gpu-a:9400/metrics", "http://[::1]:8082/metrics"],
               values=[1, 2, 4], min=2, max=4, max_concurrency=4, max_active_sessions=4,
               session_count=[100, 200, 400], duration_s=8.5, request_rate=3.5, session_rate=2.5, gpu_count=1,
               tokenizer_path=".", path=".", input=20, first_input_tokens=20, sessions=10,
               output_tokens=2, shared_prefix_ratio=0.5,
               seed=2026, prefix_groups=2, context_tokens=263168, max_tokens=256, ignore_eos=False)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.delenv("PERF_WORKBENCH_PRESETS", raising=False)
    monkeypatch.setattr(presets, "WORK", tmp_path)
    (tmp_path / "datasets").mkdir()
    (tmp_path / "datasets/requests.jsonl").write_text("{}\n")
    shutil.copytree(Path("examples/scenarios/fixtures/tokenizer"), tmp_path / "tokenizer")
    return tmp_path


def published_custom(workspace):
    path = workspace / CUSTOM_TEMPLATE.name
    shutil.copyfile(CUSTOM_TEMPLATE, path)
    return path.name


def registered(workspace, adapter, *, config_root=None):
    catalog = DatasetCatalog(config_root or workspace, workspace / "datasets")
    directory = workspace / "datasets" / adapter
    directory.mkdir()
    row = {
        "openqa": {"question": "2 + 2?", "chatgpt_answers": ["4"]},
        "sharegpt": {"id": "dialogue", "conversations": [
            {"from": "human", "value": "2 + 2?"}, {"from": "gpt", "value": "4"},
        ]},
        "openai-messages": {"id": "turn-1", "token_name": "dialogue", "created": 1,
                            "messages": [{"role": "user", "content": "2 + 2?"}]},
    }[adapter]
    (directory / "rows.jsonl").write_text(json.dumps(row) + "\n")
    item = catalog.save({
        "asset": adapter, "display_name": adapter, "normalization": {"plugin": adapter},
        "default_source": "test", "sources": {"test": {"dataset": "json", "split": "train", "data_files": "rows.jsonl"}},
    })
    return catalog, {"id": item["id"], "revision": item["revision"]}


def custom_with_active_cap(workspace):
    config = yaml.safe_load(CUSTOM_TEMPLATE.read_text())
    scheduler = config["pipeline"]["scheduler"]
    scheduler["plugin"] = "session-closed-loop"
    scheduler["settings"]["max_active_sessions"] = "<| INT[] |>"
    path = workspace / "session-sweep.yaml"
    path.write_text(yaml.safe_dump(config))
    return presets.read_template(path)


def custom_prefix_field(workspace, field, marker):
    config = yaml.safe_load(RANDOM_TEMPLATE.read_text())
    config["workbench"] = {"group": "generated"}
    recipe = config["generate_dataset"]
    recipe.update(mode="tokenid", tokenize_prompt=True, input=recipe.pop("first_input_tokens"))
    recipe[field] = f"<| {marker} |>"
    config["pipeline"]["normalization"] = {"plugin": "tokenize-prompt"}
    config["pipeline"]["executor"]["plugin"] = "openai-completions"
    path = workspace / "prefix.yaml"
    path.write_text(yaml.safe_dump(config, sort_keys=False))
    return presets.read_template(path)


def inputs(fields):
    values = {key: ANSWERS[key.split("/")[-1]] for key in fields}
    cap = presets.SCHEDULER + "max_active_sessions"
    if fields.get(cap, {}).get("kind") == "INT[]":
        values[cap] = [1, 2, 4]
    return values


def install_synthetic_chat_tokenizer(source, workspace):
    from tokenizers.pre_tokenizers import Whitespace
    from transformers import AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(source, local_files_only=True)
    tokenizer.backend_tokenizer.pre_tokenizer = Whitespace()
    tokenizer.chat_template = Path("examples/scenarios/fixtures/tokenizer/chat_template.jinja").read_text()
    tokenizer.save_pretrained(workspace / "tokenizer" / "fixture")


async def test_shared_inspector_key_must_be_an_environment_reference(tmp_path):
    source = Path("examples/response-inspector.yaml").read_text()
    async with TestClient(TestServer(create_app(tmp_path, config_root=tmp_path))) as client:
        rejected = await client.post("/api/control/upload", json={
            "name": "inspect.yaml", "content": source.replace("${DEEPSEEK_API_KEY}", "PRIVATE_JUDGE_KEY")})
        assert rejected.status == 400 and "PRIVATE_JUDGE_KEY" not in await rejected.text()
        assert not (tmp_path / "inspect.yaml").exists()
        accepted = await client.post("/api/control/upload", json={"name": "inspect.yaml", "content": source})
        assert accepted.status == 200


@pytest.mark.parametrize(("original", "duplicate"), [
    ("          apikey:", "          apikey: ${FIXTURE_JUDGE_KEY}\n"),
    ("        settings:\n          url:", "        settings: {apikey: '${FIXTURE_JUDGE_KEY}'}\n"),
    ("pipeline:\n", "pipeline: {}\n"),
])
def test_shared_inspector_rejects_duplicate_yaml_fields(tmp_path, original, duplicate):
    control = RunControl(tmp_path, tmp_path)
    source = Path("examples/response-inspector.yaml").read_text()
    source = source.replace(original, duplicate + original)
    name = "inspect.yaml"
    with pytest.raises(ValueError):
        control.upload(name, source)
    path = tmp_path / name
    assert not path.exists()
    path.write_text(source)
    for read in (lambda: control.scenario_source(name), lambda: presets.shareable_template(path)):
        with pytest.raises(ValueError) as error:
            read()
        assert "FIXTURE_JUDGE_KEY" not in str(error.value)


@pytest.mark.parametrize(("inherited", "allowed"), [
    ("${FIXTURE_JUDGE_KEY}", True), ('<| INT |>', False),
])
def test_shared_inspector_checks_overridden_merge_keys(tmp_path, inherited, allowed):
    source = Path("examples/response-inspector.yaml").read_text().replace(
        "          apikey:", f"          <<: {{apikey: '{inherited}', confidence: 0.1}}\n          apikey:",
    )
    path = tmp_path / "merge.yaml"
    path.write_text(source)
    if allowed:
        assert presets.shareable_template(path) == source.encode()
    else:
        with pytest.raises(ValueError) as error:
            presets.shareable_template(path)
        assert inherited not in str(error.value)


def test_invalid_shared_yaml_omits_source_values_from_errors(tmp_path):
    path = tmp_path / "malformed.yaml"
    path.write_text("seed: !!int fixture-value\n")
    with pytest.raises(ValueError) as error:
        presets.shareable_template(path)
    assert "fixture-value" not in str(error.value)


@pytest.mark.parametrize("target_env", [presets.KEY_ENV, "PERF_TARGET_API_KEY", "FIXTURE_EXECUTOR_KEY"])
def test_shared_inspector_rejects_target_key_references(tmp_path, target_env):
    source = Path("examples/response-inspector.yaml").read_text().replace(
        "      base_url:", "      api_keys: [{env: FIXTURE_EXECUTOR_KEY}]\n      base_url:",
    ).replace("${DEEPSEEK_API_KEY}", "${" + target_env + "}")
    path = tmp_path / "fixed.yaml"
    path.write_text(source)
    with pytest.raises(ValueError, match="Inspector"):
        presets.shareable_template(path)
    with pytest.raises(ValueError, match="Inspector"):
        presets.read_template(path)


def inspector_inputs(fields, judge_key):
    answers = {**ANSWERS, "url": "https://judge.example/v1/chat/completions", "confidence": 0.8,
               "apikey": judge_key, "api_key": "target-secret", "modelid": "judge-model",
               "delete_after_inspection": False, "concurrency": 3}
    return {key: answers[key.split("/")[-1]] for key in fields}


def test_inspector_defaults_keep_router_and_observation_independent(workspace):
    template = presets.read_template(FIXED_TEMPLATE, adapter="openqa", options=INSPECT)
    assert not any(key.startswith("/pipeline/saver/") for key in template.fields)
    values = inspector_inputs(template.fields, "judge-secret")
    for key in tuple(values):
        if key.endswith(("/delete_after_inspection", "/concurrency")):
            del values[key]
    presets._bind_parameters(template, values)
    pipeline = template.config["pipeline"]
    assert pipeline["saver"]["settings"]["body_store"] == {"enabled": True}
    judge = next(p["settings"] for p in pipeline["exporter"]["plugins"] if p["plugin"] == "response-inspector")
    assert judge["delete_after_inspection"] is True
    assert judge["concurrency"] == 1
    assert not {"trace_mode", "trace_export"} & template.config["observation"].keys()


async def test_inspector_form_cannot_bind_the_target_key(workspace):
    template = presets.read_template(FIXED_TEMPLATE, adapter="openqa", options=INSPECT)
    catalog, selection = registered(workspace, "openqa")
    values = inspector_inputs(template.fields, "${" + presets.KEY_ENV + "}")
    with pytest.raises(ValueError, match="Inspector") as error:
        await presets.launch_yaml(template, values, catalog=catalog, selection=selection)
    assert "target-secret" not in str(error.value)


@pytest.mark.parametrize(("reverse", "judge_key"), [
    (True, "inspector-secret"), (False, "inspector-secret"), (False, "${FIXTURE_JUDGE_KEY}"),
])
async def test_inspector_form_secret_uses_independent_child_env(workspace, reverse, judge_key):
    source = FIXED_TEMPLATE.read_text()
    config = yaml.safe_load(source)
    patch = config["workbench"]["controls"]["inspection"]["options"]["enabled"]["apply"]
    plugins = patch["pipeline"]["exporter"]["plugins"]
    if reverse:
        plugins.reverse()
    path = workspace / "inspect.yaml"
    RunControl(workspace, workspace).upload(path.name, yaml.safe_dump(config, sort_keys=False))
    catalog, selection = registered(workspace, "openqa")
    template = presets.read_template(path, adapter="openqa", options=INSPECT)
    values = inspector_inputs(template.fields, judge_key)
    secret = next(key for key, spec in template.fields.items() if spec.get("secret"))
    index = 0 if reverse else 1
    assert secret == f"/pipeline/exporter/plugins/{index}/settings/apikey"
    rendered, env = await presets.launch_yaml(template, values, catalog=catalog, selection=selection)
    expected_env = {presets.KEY_ENV: "target-secret"}
    reference = judge_key
    if judge_key == "inspector-secret":
        expected_env[presets.INSPECTOR_KEY_ENV] = judge_key
        reference = "${PERF_WORKBENCH_INSPECTOR_API_KEY}"
    assert env == expected_env
    assert all(value not in rendered for value in env.values())
    pipeline = yaml.safe_load(rendered)["pipeline"]
    assert pipeline["exporter"]["plugins"][index]["settings"]["apikey"] == reference
    assert pipeline["executor"]["settings"]["api_keys"] == [{"env": presets.KEY_ENV}]
    from perf_benchmark.app.main import _bind_outputs
    _bind_outputs({"pipeline": pipeline}, workspace / "run.db", managed=True)
    assert pipeline["saver"]["settings"]["body_store"] == {"enabled": True}
    assert pipeline["executor"]["settings"]["base_url"] == ANSWERS["base_url"]
    judge = pipeline["exporter"]["plugins"][index]["settings"]
    assert judge["concurrency"] == 3
    assert judge["delete_after_inspection"] is False


def test_inspector_form_rejects_aliased_secret(workspace):
    source = FIXED_TEMPLATE.read_text().replace(
        'apikey: "<| STR |>"', 'apikey: &key "<| STR |>"')
    path = workspace / "alias.yaml"
    path.write_text(source + "metadata: {leak: *key}\n")
    with pytest.raises(ValueError, match="Inspector API Key"):
        presets.read_template(path, adapter="openqa", options=INSPECT)


@pytest.mark.parametrize("path", [CUSTOM_TEMPLATE, RANDOM_TEMPLATE])
@pytest.mark.parametrize("seed", [None, 0, 2048])
async def test_seed_form_default_and_override_reach_native_config(workspace, synthetic_tokenizer_path, path, seed):
    template = presets.read_template(path)
    fields = presets.preview_fields(template)
    field = fields["/seed"]
    assert field["kind"] == "INT" and not field["required"] and field["default"] == 2026
    params = inputs(template.fields)
    if path == RANDOM_TEMPLATE:
        install_synthetic_chat_tokenizer(synthetic_tokenizer_path, workspace)
        params["/generate_dataset/model/path"] = "fixture"
    del params["/seed"]
    if seed is not None:
        params["/seed"] = seed
    launch, _ = await presets.launch_yaml(template, params)
    config = yaml.safe_load(launch)
    assert config["seed"] == (2026 if seed is None else seed)
    if path == RANDOM_TEMPLATE:
        assert "/generate_dataset/seed" not in fields
        assert config["generate_dataset"]["seed"] == config["seed"]


async def test_shared_prefix_recipe_builds_a_single_warmup_and_formal_point(workspace, synthetic_tokenizer_path):
    from perf_benchmark.app.cache_warmup import CacheWarmupSettings

    install_synthetic_chat_tokenizer(synthetic_tokenizer_path, workspace)
    template = presets.read_template(WARMUP_TEMPLATE)
    parameters = inputs({key: field for key, field in template.fields.items()
                         if field["required"] or key == presets.MODEL}) | {
        "/generate_dataset/model/path": "fixture",
        "/generate_dataset/prefix_groups": 8, "/generate_dataset/sessions": 32,
        "/generate_dataset/first_input_tokens": 32, "/generate_dataset/shared_prefix_tokens": 17,
        "/generate_dataset/output_tokens": 4,
    }
    assert presets.preview_fields(template)["/generate_dataset/first_input_tokens"]["default"] == "256K"
    assert presets.preview_fields(template)["/generate_dataset/shared_prefix_tokens"]["default"] == "235929"
    config = yaml.safe_load((await presets.launch_yaml(template, parameters))[0])
    recipe = config["generate_dataset"]
    assert recipe["first_input_tokens"] == 32 and recipe["output_tokens"] == 4
    assert recipe["shared_prefix_tokens"] == 17 and recipe["prefix_groups"] == 8
    assert recipe["seed"] == config["seed"] == 2026
    preparation = config["application"]["preparation"]
    warmup = CacheWarmupSettings.parse(preparation["cache_warmup"])
    assert warmup.source == "first_turns" and warmup.sessions == 8 and preparation["warmup_requests"] == 0
    assert warmup.repeats == warmup.concurrency == 2
    scheduler = config["pipeline"]["scheduler"]["settings"]
    assert scheduler["max_concurrency"] == 8 and scheduler["stop"]["session_count"] == recipe["sessions"] == 32


async def test_first_turn_warmup_cannot_exceed_formal_session_count_on_start(workspace):
    name = f"preset:{FIXED_TEMPLATE.stem}"
    _, selection = registered(workspace, "openai-messages")
    fields = presets.read_template(FIXED_TEMPLATE, adapter="openai-messages", options=FIRST_TURNS).fields
    parameters = inputs({key: field for key, field in fields.items() if field["required"]}) | {
        presets.MODEL: "mock", presets.SCHEDULER + "stop/session_count": 1,
        "/application/preparation/cache_warmup/sessions": 2}
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        response = await client.post("/api/control/start", json={
            "config": name, "parameters": parameters, "dataset": selection, "options": FIRST_TURNS,
        })
        assert response.status == 400
        assert "预热会话数不能超过" in await response.text()
    assert not list(workspace.glob("runs/run-*"))


async def test_workbench_previews_model_ids_without_creating_task(workspace):
    async def models(request):
        assert request.headers.get("Authorization") == "Bearer fixture-token"
        return web.json_response({"data": [{"id": "second"}, {"id": "first"}, {"id": "second"}]})

    target = web.Application()
    target.router.add_get("/gateway/v1/models", models)
    scene = published_custom(workspace)
    async with TestServer(target) as server:
        async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
            result = await client.post("/api/control/models", json={
                "config": scene, "parameters": {
                    presets.EXECUTOR + "base_url": str(server.make_url("/gateway/")),
                    presets.API_KEY: "fixture-token",
                },
            })
            assert result.status == 200, await result.text()
            assert await result.json() == {"models": ["first", "second"]}
            assert not list(workspace.glob("runs/run-*"))


@pytest.mark.parametrize(("models", "explicit", "reason"), [
    (["served-model"], None, None),
    (["served-model"], "manual-model", None),
    (["first", "second"], None, "多个模型"),
    ([], None, "没有返回可用模型"),
    (None, None, "HTTP 401"),
])
async def test_web_start_discovers_a_single_model_before_creating_task(workspace, monkeypatch, models, explicit, reason):
    calls, snapshots = [], []

    async def list_models(request):
        calls.append(request.headers.get("Authorization"))
        if models is None:
            return web.Response(status=401, text="private response body")
        return web.json_response({"data": [{"id": model} for model in models]})

    original_spawn = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        snapshots.append(Path(args[args.index("run") + 1]).read_text())
        process = await original_spawn(sys.executable, "-S", "-c", "pass", stdout=kwargs["stdout"])
        await process.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    target = web.Application()
    target.router.add_get("/gateway/v1/models", list_models)
    scenario = published_custom(workspace)
    async with TestServer(target) as server:
        async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
            preview = await (await client.get("/api/control/config", params={"name": scenario})).json()
            model_key = presets.EXECUTOR + "model"
            assert preview["fields"][model_key]["required"] is False
            parameters = inputs(preview["fields"]) | {
                presets.EXECUTOR + "base_url": str(server.make_url("/gateway/")),
                presets.API_KEY: "example-credential",
            }
            if explicit is None:
                del parameters[model_key]
            else:
                parameters[model_key] = explicit
            result = await client.post("/api/control/start", json={"config": scenario, "parameters": parameters})
            body = await result.text()
            assert calls == ([] if explicit else ["Bearer example-credential"])
            if reason:
                assert result.status == 400 and reason in body
                assert "private response body" not in body and "example-credential" not in body
                assert not snapshots and not list(workspace.glob("runs/run-*"))
            else:
                assert result.status == 200, body
                assert len(snapshots) == 1 and "example-credential" not in snapshots[0]
                settings = yaml.safe_load(snapshots[0])["pipeline"]["executor"]["settings"]
                assert settings["model"] == (explicit or models[0])


async def test_workbench_lists_dataset_groups_and_refreshes_deployment_path(workspace):
    root = workspace / "datasets"
    for name in (
        "openqa/openqa.jsonl", "mixed/test.jsonl", "mixed/train.jsonl",
        "split/test/part.jsonl", "split/train/part-1.jsonl", "split/train/part-2.jsonl",
        "parquet/part.parquet", ".staging/private.jsonl",
    ):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    (root / "outside").symlink_to(workspace, target_is_directory=True)
    (root / "openqa" / "linked.jsonl").symlink_to(root / "requests.jsonl")
    scene = published_custom(workspace)
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        response = await client.get("/api/control/config", params={"name": scene})
        field = (await response.json())["fields"][presets.DATASET]
        assert field["required"] and field["picker"] == "dataset"
        assert str(root) in field["hint"]
        assert field["choices"] == [
            {"value": "mixed/test.jsonl", "label": "mixed / test"},
            {"value": "mixed/train.jsonl", "label": "mixed / train"},
            {"value": "openqa/openqa.jsonl", "label": "openqa"},
            {"value": "split/test/part.jsonl", "label": "split / test"},
            {"value": "split/train", "label": "split / train"},
        ]
        (root / "added").mkdir()
        (root / "added/rows.jsonl").write_text("{}\n")
        response = await client.get("/api/control/config", params={"name": scene})
        assert (await response.json())["fields"][presets.DATASET]["choices"][0]["label"] == "added"
    template = presets.read_template(CUSTOM_TEMPLATE)
    effective, _ = await presets.launch_yaml(template, inputs(template.fields) | {presets.DATASET: "split/train"})
    settings = yaml.safe_load(effective)["pipeline"]["loader"]["settings"]
    assert settings["data_files"] == str(root / "split/train")
    assert settings["split"] == "train"


async def test_workbench_previews_saved_datasets_for_the_configured_split(workspace):
    root = workspace / "datasets"
    for group, split in (("train-only", "train"), ("native", "test")):
        directory = root / group
        (directory / split).mkdir(parents=True)
        (directory / "dataset_dict.json").write_text(f'{{"splits":["{split}"]}}')
        (directory / split / "state.json").write_text("{}")
    config = yaml.safe_load(CUSTOM_TEMPLATE.read_text())
    settings = config["pipeline"]["loader"]["settings"]
    settings.pop("data_files")
    settings.update(dataset="<| STR |>", split="test")
    scene = workspace / "saved.yaml"
    scene.write_text(yaml.safe_dump(config))
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        response = await client.get("/api/control/config", params={"name": scene.name})
        field = (await response.json())["fields"][presets.SAVED_DATASET]
        assert field["choices"] == [{"value": str(root / "native"), "label": "native"}]
        assert str(root) in field["hint"]


async def test_workbench_rejects_a_dataset_directory_with_files_linked_outside_the_mount(workspace):
    path = workspace / "datasets" / "unsafe"
    path.mkdir()
    external = workspace / "outside.jsonl"
    external.write_text("{}\n")
    (path / "link.jsonl").symlink_to(external)
    template = presets.read_template(CUSTOM_TEMPLATE)
    with pytest.raises(ValueError, match="数据集已挂载"):
        await presets.launch_yaml(template, inputs(template.fields) | {presets.DATASET: "unsafe"})


async def test_workbench_lists_offline_tokenizers_and_picks_up_new_model_directories(workspace):
    root = workspace / "tokenizer"
    bundle = root / "Qwen" / "Qwen3.6-27B"
    shutil.copytree(root, bundle, ignore=shutil.ignore_patterns("Qwen"))
    shutil.copytree(bundle, root / "Qwen" / "Qwen3.6-27B-FP8")
    (root / ".staging").mkdir()
    (root / ".staging" / "tokenizer.json").write_text("{}")
    (root / "outside").symlink_to(Path("examples/scenarios/fixtures/tokenizer").resolve())
    scene = published_custom(workspace)
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        response = await client.get("/api/control/config", params={"name": scene})
        field = (await response.json())["fields"][presets.TOKENIZER]
        assert field["required"] is False
        assert field["choices"] == [
            {"value": "Qwen/Qwen3.6-27B", "label": "Qwen/Qwen3.6-27B"},
            {"value": "Qwen/Qwen3.6-27B-FP8", "label": "Qwen/Qwen3.6-27B-FP8"},
        ]
        newer = root / "zai-org" / "GLM-5.3"
        shutil.copytree(bundle, newer)
        response = await client.get("/api/control/config", params={"name": scene})
        assert (await response.json())["fields"][presets.TOKENIZER]["choices"][-1] == {
            "value": "zai-org/GLM-5.3", "label": "zai-org/GLM-5.3",
        }
        response = await client.get("/api/control/config", params={"name": f"preset:{RANDOM_TEMPLATE.stem}"})
        assert (await response.json())["fields"]["/generate_dataset/model/path"]["choices"][-1]["value"] == "zai-org/GLM-5.3"
    template = presets.read_template(CUSTOM_TEMPLATE)
    effective, _ = await presets.launch_yaml(template, inputs(template.fields) | {presets.TOKENIZER: "Qwen/Qwen3.6-27B"})
    assert yaml.safe_load(effective)["pipeline"]["normalization"]["settings"]["tokenizer_path"] == str(bundle)


async def test_custom_chat_template_allows_omitted_tokenizer_and_random_recipe_requires_one(workspace):
    template = presets.read_template(CUSTOM_TEMPLATE)
    parameters = inputs(template.fields)
    del parameters[presets.TOKENIZER]
    effective, _ = await presets.launch_yaml(template, parameters)
    assert "tokenizer_path" not in yaml.safe_load(effective)["pipeline"]["normalization"]["settings"]

    prefix = presets.read_template(RANDOM_TEMPLATE)
    parameters = inputs(prefix.fields)
    del parameters["/generate_dataset/model/path"]
    with pytest.raises(ValueError, match="请选择 Tokenizer"):
        await presets.launch_yaml(prefix, parameters)


def test_custom_template_keeps_fixed_values_and_required_markers(workspace):
    custom = workspace / "custom.yaml"
    source = CUSTOM_TEMPLATE.read_text()
    custom.write_text(source.replace('tokenizer_path: "<| STR? |>"', "tokenizer_path: /work/tokenizer"))
    assert presets.TOKENIZER not in presets.preview_fields(presets.read_template(custom))

    custom.write_text(source.replace('tokenizer_path: "<| STR? |>"', 'tokenizer_path: "<| STR |>"')
                      .replace('model: "<| STR? |>"', 'model: "<| STR |>"'))
    fields = presets.preview_fields(presets.read_template(custom))
    assert fields[presets.TOKENIZER]["required"] is True
    assert fields[presets.MODEL]["required"] is True


@pytest.mark.parametrize("asset", [None, "{invalid JSON"], ids=["empty", "unreadable-tokenizer"])
async def test_start_explains_unusable_tokenizer_before_creating_task(workspace, asset):
    tokenizer = workspace / "tokenizer"
    shutil.rmtree(tokenizer)
    tokenizer.mkdir()
    if asset is not None:
        (tokenizer / "tokenizer.json").write_text(asset)
    preset = published_custom(workspace)
    fields = presets.read_template(workspace / preset).fields
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        response = await client.post("/api/control/start", json={
            "config": preset,
            "parameters": inputs(fields),
        })
        assert response.status == 400
        reason = await response.text()
        assert "Tokenizer" in reason and str(tokenizer) in reason
        assert "与模型匹配" in reason
        assert not list(workspace.glob("runs/run-*"))


async def test_clean_workbench_serves_archived_templates_after_restart(workspace):
    configs = workspace / "user-configs"
    configs.mkdir()
    originals = {f"preset:{p.stem}": p for p in TEMPLATES}
    _, selection = registered(workspace, "openqa", config_root=configs)
    for startup in range(2):
        async with TestClient(TestServer(create_app(workspace, config_root=configs))) as client:
            listing = await (await client.get("/api/control/configs")).json()
            expected = list(originals) + (["mine.yaml"] if startup else [])
            assert listing["configs"] == expected
            for name, path in originals.items():
                response = await client.get("/api/control/template", params={"name": name})
                template = await response.read()
                assert response.status == 200 and template == path.read_bytes()
                observation = yaml.safe_load(template)["observation"]
                assert observation["enabled"] is True
                assert (observation["host"], observation["advertise_host"], observation["discovery_dir"]) == (
                    "0.0.0.0", "results", "/work/targets")
                preview = await (await client.get("/api/control/config", params={"name": name})).json()
                if path in TEMPLATES[:4]:
                    assert preview["fields"] == {} and preview["controls"] == {}
                    preview = await (await client.get("/api/control/config", params={
                        "name": name, "dataset": selection["id"], "revision": selection["revision"],
                    })).json()
                    expected_form = presets.read_template(path, adapter="openqa")
                else:
                    expected_form = presets.read_template(path)
                assert preview["fields"] == presets.preview_fields(expected_form)
                assert preview["fields"]["/seed"]["default"] == 2026, name
            if not startup:
                assert not list(configs.glob("*.yaml"))
                content = SWEEP_TEMPLATE.read_text().replace("name: 并发扫描", "name: 我的扫描")
                upload = await client.post("/api/control/upload", json={"name": "mine.yaml", "content": content})
                assert upload.status == 200
    assert (configs / "mine.yaml").read_text() == content


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.stem)
def test_bundled_methods_use_a_registered_dataset_or_generate_one(path):
    template = presets.read_template(path)
    if path in TEMPLATES[:4]:
        assert template.group == "dataset"
        assert "openqa" in template.dataset_policy["accepts"]
        assert presets.DATASET not in template.fields and presets.SAVED_DATASET not in template.fields
    else:
        assert template.group == "generated" and template.dataset_policy is None
        assert "/generate_dataset/model/path" in template.fields
    assert "/seed" in template.fields
    assert template.fields["/observation/targets/gpu"]["kind"] == "STR[]"


async def test_user_sweep_keeps_request_parameters_and_all_monitor_targets(workspace):
    template = presets.read_template(CUSTOM_TEMPLATE)
    text, env = await presets.launch_yaml(template, inputs(template.fields))
    config = yaml.safe_load(text)
    assert not env and "<|" not in text
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {
        "ignore_eos": False, "max_tokens": 256,
    }
    assert config["observation"]["targets"] == {
        "engines": [{"address": "inference:9443", "scheme": "https", "metrics_path": "/prom/metrics",
                     "service_name": "inference"}],
        "gpu": [{"address": address, "scheme": "http", "metrics_path": "/metrics", "service_name": "gpu-exporter"}
                for address in ("gpu-a:9400", "[::1]:8082")],
    }
    pipeline = config["pipeline"]
    assert pipeline["normalization"]["settings"]["tokenizer_path"] == str(workspace / "tokenizer")
    assert pipeline["loader"]["settings"]["data_files"] == str(workspace / "datasets/requests.jsonl")
    assert pipeline["exporter"]["plugins"] == [{"plugin": "html"}]


@pytest.mark.parametrize("supplied,expected", [
    ({}, (4096, 1024)), ({"first_input_tokens": "2k", "output_tokens": "320"}, (2048, 320)),
])
async def test_synthetic_template_token_lengths_reach_generated_rows(workspace, synthetic_tokenizer_path, supplied, expected):
    import pyarrow.parquet as pq
    from perf_benchmark.app.workbench_prefix import prepare

    install_synthetic_chat_tokenizer(synthetic_tokenizer_path, workspace)
    template = presets.read_template(RANDOM_TEMPLATE)
    params = {**inputs({k: f for k, f in template.fields.items() if f["required"]}), presets.MODEL: "chat",
              "/generate_dataset/model/path": "fixture", "/generate_dataset/sessions": 2}
    input_field = presets.preview_fields(template)["/generate_dataset/first_input_tokens"]
    assert (input_field["kind"], input_field["default"], input_field["label"]) == ("STR", "4K", "每条输入长度")
    params.update({"/generate_dataset/" + key: length for key, length in supplied.items()})
    config = yaml.safe_load((await presets.launch_yaml(template, params))[0])
    assert config["generate_dataset"]["output_policy"] == "fixed"
    prepare(config, workspace, workspace / "tokenizer")
    rows = pq.read_table(config["pipeline"]["loader"]["settings"]["data_files"]).to_pylist()
    assert [(row["input_tokens"], row["requested_output_tokens"]) for row in rows] == [expected] * 2


@pytest.mark.parametrize("bad", [0, -3, True, 1.5, "2KB", "0K", "2.2K", "9007199254740991K"])
def test_invalid_token_lengths_are_rejected_by_the_template_binder(bad):
    template = presets.read_template(RANDOM_TEMPLATE)
    with pytest.raises(ValueError, match="Token 数"):
        presets._bind_parameters(template, {"/generate_dataset/first_input_tokens": bad}, partial=True)


@pytest.mark.parametrize("declaration", [
    '{$field: "<| BOOL?=other |>", label: Mode}',
    '{$field: "<| TOKENS?=0K |>", label: Tokens}',
    '{$field: "<| BOOL |>", label: Mode, options: {true: On}}',
    '{$field: "<| BOOL |>", label: Mode, options: {false: First, true: First}}',
    '{$field: "<| STR |>", label: First, label: Second}',
    '{$field: "<| BOOL |>", label: Mode, options: {false: First, true: Second, true: Third}}',
])
def test_malformed_form_declaration_is_rejected(workspace, declaration):
    path = workspace / "bad-field.yaml"
    path.write_text("metadata: {choice: " + declaration + "}")
    with pytest.raises(ValueError):
        presets.read_template(path)


async def test_download_upload_typed_preview_and_launch(workspace, monkeypatch):
    snapshots = []
    original_spawn = asyncio.create_subprocess_exec

    async def spawn(*args, **kwargs):
        snapshot = Path(args[args.index("run") + 1])
        snapshots.append((snapshot.read_text(), kwargs["env"]))
        process = await original_spawn(sys.executable, "-S", "-c", "pass", stdout=kwargs["stdout"])
        await process.wait()
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        catalog = await (await client.get("/api/control/configs")).json()
        assert catalog["configs"] == [f"preset:{path.stem}" for path in TEMPLATES]
        name = published_custom(workspace)
        response = await client.get("/api/control/template", params={"name": name})
        assert await response.text() == CUSTOM_TEMPLATE.read_text()
        source = (await response.text()).replace("stream: true", 'stream: "<| BOOL |>" # 是否流式输出')
        upload = await client.post("/api/control/upload", json={"name": "custom.yaml", "content": source})
        assert upload.status == 200, await upload.text()
        fields = (await (await client.get("/api/control/config", params={"name": "custom.yaml"})).json())["fields"]
        stream = presets.EXECUTOR + "stream"
        assert fields.pop(stream) == {"kind": "BOOL", "required": True, "hint": "是否流式输出"}
        params = {**inputs(fields), stream: False, presets.API_KEY: "example-credential"}
        values = "/pipeline/scheduler/settings/sweep/values"
        count = "/pipeline/scheduler/settings/stop/session_count"
        assert fields[count]["pairedWith"] == values
        assert fields[count]["sweepAxis"] == fields[values]["sweepAxis"] == "max_concurrency"
        for invalid in ([100, 200], [100, 200, 300, 400], [100, False, 400], [100, 0, 400], 100, {"per_concurrency": 2}):
            rejected = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | {count: invalid}})
            assert rejected.status == 400
        for change in ({stream: "false"}, {values: [True]}, {values: [1.2]}, {presets.DATASET: "/etc/passwd"},
                       {"/observation/targets/engines": "ftp://bad:8000/metrics"},
                       {"/observation/targets/gpu": "http://valid:9400/metrics"},
                       {"/observation/targets/gpu": ["http://valid:9400/metrics", "http://user:pass@bad"]},
                       {"/observation/targets/gpu": ["http://valid/metrics,http://other/metrics"]},
                       {"/observation/targets/gpu": ["http://valid/<|STR[]?|>"]},
                       {"/observation/targets/gpu": [False]},
                       {"fixed-setting": 3}, {presets.EXECUTOR + "base_url": "https://name:password@host"}):
            bad = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | change})
            assert bad.status == 400
        for bad_params in (params | {presets.API_KEY: "<| PAD |>"}, params | {presets.EXECUTOR + "model": "x<| INT? |>"},
                           params | {stream: None}, params | {values: [0]}, params | {values: [1, 1]},
                           {k: v for k, v in params.items() if k != presets.DATASET}):
            rejected = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": bad_params})
            assert rejected.status == 400
        assert not snapshots
        assert not list(workspace.glob("runs/run-*"))
        good = await client.post("/api/control/start", json={"config": "custom.yaml", "parameters": params | {count: [100, 200, 400]}})
        assert good.status == 200, await good.text()
    [(text, env)] = snapshots
    assert "example-credential" not in text and env[presets.KEY_ENV] == "example-credential"
    settings = yaml.safe_load(text)["pipeline"]["executor"]["settings"]
    assert yaml.safe_load(text)["pipeline"]["scheduler"]["settings"]["stop"] == {"session_count": [100, 200, 400]}
    assert settings["stream"] is False and settings["api_keys"] == [{"env": presets.KEY_ENV}]
    assert (workspace / "custom.yaml").read_text() == source


@pytest.mark.parametrize("group,endpoint,expected", [
    ("gpu", [], {}), ("engines", "https://engine", {"engines": [
        {"address": "engine:443", "scheme": "https", "metrics_path": "/metrics", "service_name": "inference"}]}),
    ("gpu", ["http://gpu/custom"], {"gpu": [
        {"address": "gpu:80", "scheme": "http", "metrics_path": "/custom", "service_name": "gpu-exporter"}]}),
    ("engines", "https://model/内部authorization检查", {"engines": [
        {"address": "model:443", "scheme": "https", "metrics_path": "/内部authorization检查", "service_name": "inference"}]}),
    ("engines", "https://engine/metrics\nhttp://node:9100/metrics\nhttps://node:9256/proc/metrics", {"engines": [
        {"address": "engine:443", "scheme": "https", "metrics_path": "/metrics", "service_name": "inference"},
        {"address": "node:9100", "scheme": "http", "metrics_path": "/metrics", "service_name": "inference"},
        {"address": "node:9256", "scheme": "https", "metrics_path": "/proc/metrics", "service_name": "inference"}]}),
])
async def test_optional_monitoring_groups(workspace, group, endpoint, expected):
    template = presets.read_template(CUSTOM_TEMPLATE)
    params = inputs({k: v for k, v in template.fields.items() if v["required"]})
    rendered, _ = await presets.launch_yaml(template, params | {presets.MODEL: "chat", f"/observation/targets/{group}": endpoint})
    assert yaml.safe_load(rendered)["observation"]["targets"] == expected


@pytest.mark.parametrize("address", ["https://model/ſk-example000", "https://model/authorızation/metrics"])
async def test_monitor_targets_reject_credential_markers_in_paths(workspace, address):
    template = presets.read_template(CUSTOM_TEMPLATE)
    params = inputs({k: v for k, v in template.fields.items() if v["required"]})
    with pytest.raises(ValueError, match="不可包含凭据"):
        await presets.launch_yaml(template, params | {"/observation/targets/engines": address})


@pytest.mark.parametrize("trace_enabled", [False, True])
async def test_native_workbench_keeps_observer_loopback_with_optional_trace(workspace, monkeypatch, trace_enabled):
    monkeypatch.setenv("PERF_WORKBENCH_OBSERVER_BIND", "127.0.0.1")
    monkeypatch.setenv("PERF_WORKBENCH_OBSERVER_HOST", "host.lima.internal")
    monkeypatch.setenv("PERF_WORKBENCH_OTLP_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    if trace_enabled:
        monkeypatch.setenv("PERF_WORKBENCH_TRACE_MODE", "observe")
        monkeypatch.setenv("PERF_WORKBENCH_TRACE_SAMPLE_RATE", "1.0")
    else:
        monkeypatch.delenv("PERF_WORKBENCH_TRACE_MODE", raising=False)
        monkeypatch.delenv("PERF_WORKBENCH_TRACE_SAMPLE_RATE", raising=False)
    template = presets.read_template(CUSTOM_TEMPLATE)
    params = inputs({key: field for key, field in template.fields.items() if field["required"]})
    rendered, _ = await presets.launch_yaml(template, params | {presets.MODEL: "chat"})
    observation = yaml.safe_load(rendered)["observation"]
    assert observation["host"] == "127.0.0.1"
    assert observation["advertise_host"] == "host.lima.internal"
    assert observation["otlp_endpoint"] == "http://127.0.0.1:4318/v1/traces"
    assert observation["discovery_dir"] == str(workspace / "targets")
    assert observation.get("trace_mode") == ("observe" if trace_enabled else None)
    assert observation["sample_rate"] == (1.0 if trace_enabled else 0.01)


async def test_session_counts_validate_against_fixed_template_points(workspace):
    path = workspace / "fixed-points.yaml"
    path.write_text(CUSTOM_TEMPLATE.read_text().replace('values: "<| INT[] |>"', "values: [4, 2]"))
    template = presets.read_template(path)
    count = presets.SCHEDULER + "stop/session_count"
    assert template.fields[count]["pairedWith"] == [4, 2]
    with pytest.raises(ValueError):
        await presets.launch_yaml(template, inputs(template.fields) | {count: [100]})
    template = presets.read_template(path)
    text, _ = await presets.launch_yaml(template, inputs(template.fields) | {count: [40, 20]})
    assert yaml.safe_load(text)["pipeline"]["scheduler"]["settings"]["stop"] == {"session_count": [40, 20]}


@pytest.mark.parametrize("adapter", ["openqa", "sharegpt"])
async def test_rate_sweep_fields_bind_decimal_rates_and_point_counts(adapter, workspace):
    catalog, selection = registered(workspace, adapter)
    options = {"rate_mode": "sweep", "stop": "count", "tier_count": "per_tier", "arrival": "poisson"}
    template = presets.read_template(RATE_TEMPLATE, adapter=adapter, options=options)
    rates, counts = (presets.SCHEDULER + key for key in ("sweep/values", "stop/session_count"))
    fields = presets.preview_fields(template)
    assert fields[rates]["sweepAxis"] == fields[counts]["sweepAxis"] == "request_rate"
    assert fields[rates]["kind"] == "FLOAT[]" and fields[counts]["pairedWith"] == rates
    params = inputs(fields) | {rates: [2.5, 0.25], counts: [8, 4], "/seed": 0}
    launch, _ = await presets.launch_yaml(template, params, catalog=catalog, selection=selection)
    config = yaml.safe_load(launch)
    settings = config["pipeline"]["scheduler"]["settings"]
    assert settings["sweep"] == {"axis": "request_rate", "values": [2.5, 0.25]}
    assert settings["stop"] == {"session_count": [8, 4]}
    assert settings["arrival_distribution"] == "poisson" and config["seed"] == 0
    assert "request_rate" not in settings
    for change in ({rates: [0.25, False]}, {rates: [0.25, float("inf")]}, {rates: [0.0, 5.5]},
                   {rates: [2, 2.0]}, {counts: [8]}, {counts: [8, 0]}):
        with pytest.raises(ValueError):
            template = presets.read_template(RATE_TEMPLATE, adapter=adapter, options=options)
            await presets.launch_yaml(template, params | change, catalog=catalog, selection=selection)


async def test_custom_int_default_survives_aliases_and_blank_input(workspace):
    path = workspace / "defaults.yaml"
    path.write_text(CUSTOM_TEMPLATE.read_text().replace('seed: "<| INT? |>"', 'seed: &myseed "<| INT?=2048 |>"')
                    + "\nmetadata: {copied_seed: *myseed}\n")
    for supplied, expected in ((None, 2048), (0, 0), (-34, -34)):
        template = presets.read_template(path)
        assert template.fields["/seed"]["default"] == 2048
        launch, _ = await presets.launch_yaml(template, inputs(template.fields) | {"/seed": supplied})
        config = yaml.safe_load(launch)
        assert config["seed"] == config["metadata"]["copied_seed"] == expected


@pytest.mark.parametrize("cap", [8, [2, 8]])
async def test_multi_turn_cap_accepts_shared_or_per_point_values(workspace, cap):
    template = custom_with_active_cap(workspace)
    key = presets.SCHEDULER + "max_active_sessions"
    assert template.fields[key]["allowScalar"]
    params = inputs(template.fields) | {key: cap, presets.SCHEDULER + "sweep/values": [2, 8],
                                        presets.SCHEDULER + "stop/session_count": [4, 12]}
    launch, _ = await presets.launch_yaml(template, params)
    assert yaml.safe_load(launch)["pipeline"]["scheduler"]["settings"]["max_active_sessions"] == cap


@pytest.mark.parametrize("cap", ['"<| INT[] |>"', "[2, 3]"])
def test_rate_sweep_rejects_active_cap_list_before_showing_form(workspace, cap):
    config = yaml.safe_load(CUSTOM_TEMPLATE.read_text())
    config["pipeline"]["scheduler"] = {
        "plugin": "session-open-loop",
        "settings": {
            "session_rate": 2, "max_active_sessions": yaml.safe_load(cap), "max_pending_sessions": 256,
            "max_pending_requests": 256, "sweep": {"axis": "request_rate", "values": "<| FLOAT[] |>"},
        },
    }
    with pytest.raises(ValueError, match="活跃会话上限列表"):
        RunControl(workspace, workspace).upload("custom.yaml", yaml.safe_dump(config))
    assert not (workspace / "custom.yaml").exists()


@pytest.mark.parametrize("directory,mode,enabled", [(None, None, True), ("custom", "benchmark", True),
                                                    ("custom", None, False)])
async def test_trace_policy_is_independent_of_discovery_directory(workspace, monkeypatch, directory, mode, enabled):
    monkeypatch.setenv("PERF_WORKBENCH_TRACE_MODE", "observe")
    monkeypatch.setenv("PERF_WORKBENCH_TRACE_SAMPLE_RATE", "0.5")
    template = presets.read_template(CUSTOM_TEMPLATE)
    obs = template.config["observation"]
    obs.pop("discovery_dir")
    if directory:
        obs["discovery_dir"] = directory
    if mode:
        obs["trace_mode"] = mode
    obs["enabled"] = enabled
    params = inputs({key: field for key, field in template.fields.items() if field["required"] or key == presets.MODEL})
    launch, _ = await presets.launch_yaml(template, params)
    effective = yaml.safe_load(launch)["observation"]
    assert effective.get("discovery_dir") == directory
    assert effective.get("trace_mode") == (mode or ("observe" if enabled else None))
    assert effective["sample_rate"] == (0.5 if enabled else 0.01)


async def test_warmup_budget_rejected_before_dataset_generation(workspace, synthetic_tokenizer_path):
    from perf_benchmark.app.control import RunControl

    install_synthetic_chat_tokenizer(synthetic_tokenizer_path, workspace)
    template = presets.read_template(WARMUP_TEMPLATE)
    params = inputs({key: field for key, field in template.fields.items() if field["required"] or key == presets.MODEL})
    params.update({"/generate_dataset/model/path": "fixture", "/generate_dataset/prefix_groups": 1,
                   "/generate_dataset/sessions": 4, "/application/preparation/cache_warmup/repeats": 10001,
                   "/generate_dataset/first_input_tokens": 32, "/generate_dataset/shared_prefix_tokens": 17,
                   "/generate_dataset/output_tokens": 4})
    with pytest.raises(ValueError, match="预热总请求上限"):
        await RunControl(workspace, workspace).start(f"preset:{WARMUP_TEMPLATE.stem}", params)
    assert not list(workspace.glob("runs/run-*"))
    template.config["application"]["preparation"]["cache_warmup"]["request_limit"] = 2
    params.update({"/generate_dataset/prefix_groups": 2, "/application/preparation/cache_warmup/repeats": 2})
    with pytest.raises(ValueError, match="预热总请求上限"):
        await presets.launch_yaml(template, params)
    template = presets.read_template(WARMUP_TEMPLATE)
    template.config["application"]["preparation"]["cache_warmup"]["request_limit"] = 4
    rendered, _ = await presets.launch_yaml(template, params)
    assert yaml.safe_load(rendered)["application"]["preparation"]["cache_warmup"]["request_limit"] == 4


async def test_first_turns_budget_uses_all_selected_inputs(workspace):
    catalog, selection = registered(workspace, "openai-messages")
    template = presets.read_template(FIXED_TEMPLATE, adapter="openai-messages", options=FIRST_TURNS)
    template.config["application"]["preparation"]["cache_warmup"].update(repeats=2, request_limit=3)
    params = inputs({key: field for key, field in template.fields.items() if field["required"] or key == presets.MODEL})
    params.update({"/application/preparation/cache_warmup/sessions": 2, presets.SCHEDULER + "stop/session_count": 2})
    with pytest.raises(ValueError, match="预热总请求上限"):
        await presets.launch_yaml(template, params, catalog=catalog, selection=selection)


async def test_downloaded_preset_with_aliased_scheduler_settings_uploads(workspace):
    name = f"preset:{WARMUP_TEMPLATE.stem}"
    async with TestClient(TestServer(create_app(workspace, config_root=workspace))) as client:
        source = await (await client.get("/api/control/template", params={"name": name})).text()
        response = await client.post("/api/control/upload", json={"name": "reused.yaml", "content": source})
        assert response.status == 200, await response.text()
        fields = await (await client.get("/api/control/config", params={"name": "reused.yaml"})).json()
        assert "/generate_dataset/prefix_groups" in fields["fields"]


async def test_reject_undersampled_search(workspace):
    catalog, selection = registered(workspace, "openqa")
    template = presets.read_template(SEARCH_TEMPLATE, adapter="openqa")
    params = {presets.BASE_URL: "http://inference:8000", presets.MODEL: "fixture", presets.SCHEDULER + "sweep/search/max": 32}
    with pytest.raises(ValueError, match="至少需要 132 个会话"):
        await presets.launch_yaml(template, params, catalog=catalog, selection=selection)


async def test_multi_turn_cap_rejected_before_launch(workspace):
    template = custom_with_active_cap(workspace)
    cap = presets.SCHEDULER + "max_active_sessions"
    assert template.fields[cap]["minimumFrom"] == presets.SCHEDULER + "sweep/values"
    assert template.fields[cap]["pairedWith"] == presets.SCHEDULER + "sweep/values"
    with pytest.raises(ValueError, match="第 3 档活跃会话上限至少应为 4"):
        await presets.launch_yaml(template, inputs(template.fields) | {cap: [1, 3, 3]})


@pytest.mark.parametrize("field,marker,value", [
    ("shared_prefix_ratio", "FLOAT", 0.5),
    ("shared_prefix_tokens", "INT", 10),
    ("target_prefix_hit_rate", "FLOAT", 0.45),
])
async def test_prefix_task_generates_exact_ids(workspace, field, marker, value):
    import pyarrow.parquet as pq
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from transformers import PreTrainedTokenizerFast
    from perf_benchmark.app.workbench_prefix import prepare

    root = workspace / "tokenizer"
    tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "one": 1, "two": 2}, unk_token="[UNK]"))
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]").save_pretrained(root)
    template = custom_prefix_field(workspace, field, marker)
    key = "/generate_dataset/" + field
    assert template.fields[key]["kind"] == marker
    params = inputs({k: v for k, v in template.fields.items() if k != key}) | {key: value}
    text, _ = await presets.launch_yaml(template, params)
    config = yaml.safe_load(text)
    fixed = workspace / "fixed-prefix.yaml"
    fixed.write_text(text)
    fixed_template = presets.read_template(fixed)
    assert fixed_template.fields == {}
    assert yaml.safe_load((await presets.launch_yaml(fixed_template, {}))[0]) == config
    prepare(config, workspace, root)
    result = Path(config["pipeline"]["loader"]["settings"]["data_files"])
    rows = pq.read_table(result).to_pylist()
    assert len(rows) == 10 and all(len(row["prompt"]) == 20 for row in rows)
    assert all(row["prompt"][:10] == rows[0]["prompt"][:10] for row in rows)
    assert yaml.safe_load(result.with_name("manifest.yaml").read_text())["shared_prefix_tokens"] == 10
    assert "generate_dataset" not in config


@pytest.mark.parametrize("ratio", [-0.5, 1.1, "50%", {"shared_prefix_tokens": 10}])
async def test_invalid_prefix_ratio_rejected_before_registration(workspace, ratio):
    template = custom_prefix_field(workspace, "shared_prefix_ratio", "FLOAT")
    with pytest.raises(ValueError):
        await presets.launch_yaml(template, inputs(template.fields) | {"/generate_dataset/shared_prefix_ratio": ratio})
    assert not (workspace / "runs").exists()


async def test_aliases_lists_and_comments_bind_by_location(workspace):
    source = CUSTOM_TEMPLATE.read_text() + '''
metadata:
  groups:
  - factor: &factor "<| FLOAT |>"  # 系数 # 可以为零
    enabled: "<| BOOL |>"  # 是否启用
  - factor: *factor
    enabled: false
  label: 'literal <|im_end|> suffix'
'''
    path = workspace / "nested.yaml"
    path.write_text(source)
    template = presets.read_template(path)
    assert template.fields["/metadata/groups/0/factor"] == {"kind": "FLOAT", "required": True, "hint": "系数 # 可以为零"}
    assert "/metadata/groups/1/factor" not in template.fields
    answers = inputs({k: v for k, v in template.fields.items() if not k.startswith("/metadata/")})
    text, _ = await presets.launch_yaml(template, answers | {"/metadata/groups/0/factor": 0, "/metadata/groups/0/enabled": False})
    meta = yaml.safe_load(text)["metadata"]
    assert meta["groups"] == [{"factor": 0.0, "enabled": False}] * 2
    assert type(meta["groups"][1]["factor"]) is float
    assert meta["label"] == "literal <|im_end|> suffix"


@pytest.mark.parametrize("change", [
    ('"<| INT[] |>"', '"<| PAD |>"'),
    ('timeout_seconds: 120', 'timeout_seconds: &shared "<| STR |>"'),
])
def test_unknown_marker_and_aliased_secret_rejected(workspace, change):
    source = CUSTOM_TEMPLATE.read_text().replace(*change)
    if "&shared" in source:
        source = source.replace('api_key: "<| STR? |>"', 'api_key: *shared')
    path = workspace / "invalid.yaml"
    path.write_text(source)
    with pytest.raises(ValueError, match="占位符"):
        presets.read_template(path)


async def test_optional_omissions_preserve_false_zero_and_list_positions(workspace):
    source = CUSTOM_TEMPLATE.read_text() + """
metadata:
  flags: ["<| STR? |>", keep, "<| INT? |>", "<| BOOL? |>"]
  factor: &factor "<| FLOAT? |>"
  copy: *factor
  numbers: "<| INT[]? |>"
  names: "<| STR[] |>"
  extra: "<| STR[]? |>"
"""
    path = workspace / "optional.yaml"
    path.write_text(source)
    template = presets.read_template(path)
    values = inputs({k: v for k, v in template.fields.items() if v["required"] and k != "/metadata/names"})
    with pytest.raises(ValueError, match="必填"):
        await presets.launch_yaml(template, values | {"/metadata/names": []})
    template = presets.read_template(path)
    values["/metadata/names"] = ["worker A", "worker B"]
    text, environment = await presets.launch_yaml(template, values | {
        presets.MODEL: "chat",
        "/metadata/flags/2": 0, "/metadata/flags/3": False, "/metadata/numbers": None})
    assert not environment and "<|" not in text
    config = yaml.safe_load(text)
    assert config["metadata"] == {"flags": ["keep", 0, False], "names": ["worker A", "worker B"]}
    assert config["hooks"]["events"]["trial.before_start"][0]["settings"]["parameters"] == {}
    assert [type(x) for x in config["metadata"]["flags"]] == [str, int, bool]
    assert "api_key" not in config["pipeline"]["executor"]["settings"]


@pytest.mark.parametrize("line", [
    'label: "model-<| PAD |>"', 'label: "model-<| STR? |>"', '"key<| INT |>": true',
    r'label: "prefix\x3c| PAD |>"',
])
def test_embedded_marker_in_fixed_config_cannot_launch(workspace, line):
    path = workspace / "fixed.yaml"
    path.write_text(line)
    with pytest.raises(ValueError, match="占位符|字段名"):
        presets.read_template(path)

def test_plain_yaml_with_comment_or_escape_keeps_normal_alias_handling(workspace):
    path = workspace / "ordinary.yaml"
    path.write_text(r'''# documentation example: <| PAD |>
notes: &shared ["quoted\ntext"]
copy: *shared
''')
    assert presets.read_template(path) is None


@pytest.mark.parametrize("name", ["empty.jsonl", "wrong.mp3"])
async def test_unusable_local_dataset_is_rejected_before_launch(workspace, name):
    (workspace / "datasets" / name).write_text("" if name == "empty.jsonl" else "data")
    template = presets.read_template(CUSTOM_TEMPLATE)
    with pytest.raises(ValueError, match="数据集路径、文件格式"):
        await presets.launch_yaml(template, inputs(template.fields) | {presets.DATASET: name})
