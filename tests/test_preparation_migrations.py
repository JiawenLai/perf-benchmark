from __future__ import annotations

import pytest

from perf_benchmark.datasets.preparation.migrations import retired_dataset_setting_error


@pytest.mark.parametrize("name", ["normalizer", "adapter", "builder"])
def test_retired_dataset_settings_provide_one_migration_path(name):
    error = retired_dataset_setting_error(name)

    assert "dataset.profile" in str(error)
    assert "Dataset Preparation Route" in str(error)
