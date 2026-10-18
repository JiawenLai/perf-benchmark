"""M2 packs: existing configs load and their in-repo samples open."""

import json
from pathlib import Path

from perf_benchmark.app.config import load_config
from perf_benchmark.plugins import create_registry

ROOT = Path(__file__).resolve().parents[2]

OPEN_PATHS = (
    "docs/m2-scenario-packs.md",
    "examples/gsm8k-openai.yaml",
    "examples/data/sharegpt.jsonl",
    "examples/sharegpt-recorded-openai.yaml",
    "examples/scenarios/03-sweep-multiturn-sharegpt.yaml",
    "examples/scenarios/02-sweep-single-longbench.yaml",
    "examples/scenarios/data/longbench_v1.jsonl",
    "examples/openai-embeddings.yaml",
    "examples/data/openai-embeddings-small.jsonl",
    "examples/rerank.yaml",
    "examples/data/rerank-small.jsonl",
    "examples/protocol/rerank-usage.yaml",
    "examples/protocol/data/rerank-random.jsonl",
    "examples/protocol/samples/rerank-usage.json",
)


def _load(relative: str):
    return load_config(ROOT / relative)


def _data_paths(config, base: Path) -> list[Path]:
    value = config["pipeline"]["loader"]["settings"]["data_files"]
    items = value if isinstance(value, list) else [value]
    return [(base / item).resolve() for item in items]


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_m2_doc_links_files_that_open():
    text = (ROOT / "docs/m2-scenario-packs.md").read_text(encoding="utf-8")
    for relative in OPEN_PATHS:
        if relative != "docs/m2-scenario-packs.md":
            assert relative in text
        path = ROOT / relative
        assert path.is_file()
        assert path.stat().st_size > 0


def test_chat_gsm8k_config_and_sharegpt_sample_open():
    gsm8k, _ = _load("examples/gsm8k-openai.yaml")
    assert gsm8k["pipeline"]["normalization"]["plugin"] == "gsm8k"
    assert gsm8k["pipeline"]["executor"]["plugin"] == "openai-chat"
    assert gsm8k["pipeline"]["scheduler"]["settings"]["max_concurrency"] == 1

    sample = _rows(ROOT / "examples/data/sharegpt.jsonl")
    assert len(sample) == 1
    assert sample[0]["id"] == "sharegpt-example"
    assert [turn["from"] for turn in sample[0]["conversations"]] == ["human", "gpt", "human", "gpt"]

    recorded, base = _load("examples/sharegpt-recorded-openai.yaml")
    assert recorded["pipeline"]["normalization"]["plugin"] == "sharegpt"
    assert recorded["pipeline"]["normalization"]["settings"]["multi_turn"] is True
    assert recorded["pipeline"]["normalization"]["settings"]["live_continuation"] is False
    assert _data_paths(recorded, base) == [(ROOT / "examples/data/sharegpt.jsonl").resolve()]

    sweep, sweep_base = _load("examples/scenarios/03-sweep-multiturn-sharegpt.yaml")
    assert sweep["pipeline"]["scheduler"]["settings"]["sweep"]["values"] == [1, 2, 4, 8, 16]
    assert _data_paths(sweep, sweep_base) == [(ROOT / "examples/data/sharegpt.jsonl").resolve()]

    bound = create_registry().bind_pipeline(recorded["pipeline"])
    drafts = list(bound["normalization"].plugin.normalize_record(sample[0], 0))
    assert [draft.turn_id for draft in drafts] == [
        "sharegpt-example:turn-1",
        "sharegpt-example:turn-2",
    ]


def test_longbench_sweep_sample_opens():
    config, base = _load("examples/scenarios/02-sweep-single-longbench.yaml")
    assert config["name"] == "02-sweep-single-longbench"
    assert config["pipeline"]["normalization"]["plugin"] == "longbench_v1"
    assert config["pipeline"]["scheduler"]["settings"]["sweep"]["values"] == [1, 2, 4, 8, 16]
    assert config["pipeline"]["executor"]["settings"]["cache_salt_enabled"] is False
    path = _data_paths(config, base)[0]
    assert path == (ROOT / "examples/scenarios/data/longbench_v1.jsonl").resolve()
    row = _rows(path)[0]
    assert row["id"] == "mock-longbench-1"
    assert isinstance(row["question"], str) and row["question"]
    bound = create_registry().bind_pipeline(config["pipeline"])
    draft = next(bound["normalization"].plugin.normalize_record(row, 0))
    assert draft.requested_output_tokens == 256
    assert draft.request["messages"][0]["content"] == row["question"]


def test_embedding_and_rerank_samples_open_with_usage():
    cases = (
        (
            "examples/openai-embeddings.yaml",
            "embedding",
            "openai-embeddings",
            "results/openai-embeddings.html",
        ),
        ("examples/rerank.yaml", "rerank", "rerank", "results/rerank.html"),
        ("examples/protocol/rerank-usage.yaml", "rerank", "rerank", "results/rerank-usage.html"),
    )
    registry = create_registry()
    for relative, normalization, executor, report in cases:
        config, base = _load(relative)
        assert config["pipeline"]["normalization"]["plugin"] == normalization
        assert config["pipeline"]["executor"]["plugin"] == executor
        assert config["pipeline"]["exporter"]["plugins"][0]["settings"]["output"] == report
        paths = _data_paths(config, base)
        assert len(paths) == 1 and paths[0].is_file()
        row = _rows(paths[0])[0]
        draft = next(
            registry.bind_pipeline(config["pipeline"])["normalization"].plugin.normalize_record(
                row, 0
            )
        )
        assert draft.input_kind == ("embedding" if normalization == "embedding" else "rerank")

    embedding = _rows(ROOT / "examples/data/openai-embeddings-small.jsonl")[0]
    assert embedding["id"] == "batch-1"
    assert embedding["input"] == ["Measure inference latency.", "Compare vector similarity."]
    rerank = _rows(ROOT / "examples/data/rerank-small.jsonl")[0]
    assert rerank["query"] and len(rerank["documents"]) == 2

    usage = json.loads(
        (ROOT / "examples/protocol/samples/rerank-usage.json").read_text(encoding="utf-8")
    )
    assert usage["usage"] == {"prompt_tokens": 48, "total_tokens": 48}
    assert len(usage["results"]) == 3
