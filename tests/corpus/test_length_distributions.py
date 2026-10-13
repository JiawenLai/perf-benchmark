import numpy as np
import pytest

from perf_benchmark.corpus.synthetic import length_sampler


def test_lognormal_uses_log_parameters_and_clips_before_truncating():
    spec = {"method": "lognormal", "min": 4, "max": 512, "mean": 4, "sigma": 1.5}
    expected_rng = np.random.default_rng(42)
    expected = [int(np.clip(expected_rng.lognormal(4, 1.5), 4, 512)) for _ in range(128)]
    draw = length_sampler(spec, np.random.default_rng(42))
    actual = [draw() for _ in range(128)]
    assert actual == expected and min(actual) == 4 and max(actual) == 512
    fixed = length_sampler({**spec, "sigma": 0}, np.random.default_rng(7))
    assert fixed() == int(np.exp(4))


@pytest.mark.parametrize("changes", [{"sigma": -1}, {"sigma": True}, {"sigma": float("inf")},
                                      {"mean": float("nan")}, {"variance": 2}, {"min": 513}])
def test_lognormal_rejects_invalid_parameters(changes):
    spec = {"method": "lognormal", "min": 4, "max": 512, "mean": 4, "sigma": 1.5, **changes}
    with pytest.raises(ValueError):
        length_sampler(spec, np.random.default_rng(42))
