import pytest
import yaml

from perf_benchmark.app.config import load_config
from perf_benchmark.corpus.service import execute
from perf_benchmark.pipeline.coordinator import Coordinator


@pytest.mark.parametrize("seed", [True, 1.5, "42", None, float("nan")])
async def test_invalid_root_seed_is_rejected_before_resources(tmp_path, seed):
    config = {"seed": seed, "pipeline": {}}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="seed"):
        load_config(path)
    with pytest.raises(ValueError, match="seed"):
        await Coordinator().execute(config, base_dir=tmp_path)
    with pytest.raises(ValueError, match="seed"):
        await execute("generate", path, tmp_path / "output")
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("config, expected", [({}, 0), ({"seed": 42}, 42), ({"seed": -7}, -7)])
def test_root_seed_default_and_integer_values(tmp_path, config, expected):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(config))
    loaded, _ = load_config(path)
    assert loaded["seed"] == expected
