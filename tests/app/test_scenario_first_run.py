"""Fresh-clone mock entry: pinned Rust toolchain and the committed tokenizer fixture."""

import importlib.util
from pathlib import Path

from perf_benchmark.core.tokenization import ModelTokenizer

ROOT = Path(__file__).resolve().parents[2]


def _runner():
    path = ROOT / "examples/scenarios/run.py"
    spec = importlib.util.spec_from_file_location("scenario_runner", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_repo_root_pins_the_rust_toolchain_used_by_uv_sync():
    text = (ROOT / "rust-toolchain.toml").read_text(encoding="utf-8")
    assert 'channel = "1.87.0"' in text
    assert not (ROOT / "perf_benchmark/rust-toolchain.toml").exists()


def test_mock_fixture_tokenizer_counts_whitespace_words():
    tokenizer = ModelTokenizer(ROOT / "examples/scenarios/fixtures/tokenizer")
    assert tokenizer.count_batch(["hello world"]) == [2]


def test_mock_smoke_uses_fixture_tokenizer_and_results_dir(tmp_path):
    module = _runner()
    stages = {
        "normalization": {"plugin": "longbench_v1", "settings": {"tokenizer_path": "missing"}},
        "scheduler": {"settings": {"sweep": {}}},
        "loader": {"settings": {}},
    }
    module.apply_smoke(stages)
    assert stages["scheduler"]["settings"]["stop"] == {"session_count": 8}
    module.use_mock_tokenizer(stages)
    assert Path(stages["normalization"]["settings"]["tokenizer_path"]) == module.FIXTURE_TOKENIZER
    directory = module.allocate_result_directory("02-sweep-single-longbench", tmp_path)
    assert directory.parent == tmp_path.resolve()
    assert directory.is_dir()
