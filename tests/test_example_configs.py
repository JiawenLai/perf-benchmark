from pathlib import Path

from perf_benchmark.config.loader import load_effective_config


def test_all_checked_in_examples_are_valid_effective_configs() -> None:
    examples = sorted(Path("examples").rglob("*.toml"))
    assert len(examples) >= 25
    for path in examples:
        config = load_effective_config(path)
        assert config.target.base_url
        assert config.dataset.work_dir
        assert config.output.result_db
