from __future__ import annotations

import sqlite3

import pytest

from perf_benchmark.application.plugin_execution import reconstruct_plugin_config
from perf_benchmark.datasets.selection_config import FirstSelectorPluginConfig, SelectorPluginConfig
from perf_benchmark.core.plugins import PluginBinding
from perf_benchmark.results.evidence import (
    MAX_SWEEP_POINT_METRICS,
    read_sweep_point_evidence,
)
from perf_benchmark.results.schema import ResultDatabase


def test_frozen_binding_reconstructs_config_without_parallel_authority() -> None:
    binding = PluginBinding(
        "selector", "first", "1", config={"limit": 2}, factory=object()
    )

    frozen = reconstruct_plugin_config(binding, SelectorPluginConfig)
    assert frozen == FirstSelectorPluginConfig(limit=2)


def test_sweep_point_evidence_validates_counts_and_formula_version(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "evidence.db")
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability,valid_sample_count,expected_sample_count,missing_sample_count) "
            "VALUES ('trial','sweep-point','point','overall','repetition_valid','value',2,"
            "'repetitions','repetition-v2','available',2,3,1)"
        )
        connection.execute(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability) VALUES ('trial','sweep-point','point','overall',"
            "'repetition_expected','value',3,'repetitions','repetition-v2','available')"
        )

    with pytest.raises(ValueError, match="incomplete point sample facts"):
        read_sweep_point_evidence(database, "point")

    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE metric_points SET formula_version='future-v3' WHERE scope_id='point'"
        )
    with pytest.raises(ValueError, match="unsupported Sweep Point evidence formula"):
        read_sweep_point_evidence(database, "point")


def test_sweep_point_evidence_rejects_unbounded_metric_facts(tmp_path) -> None:
    database = ResultDatabase(tmp_path / "bounded-evidence.db")
    rows = [
        (
            "trial",
            "sweep-point",
            "point",
            "overall",
            f"metric-{index}",
            "value",
            1,
            "count",
            "repetition-v2",
            "available",
        )
        for index in range(MAX_SWEEP_POINT_METRICS + 1)
    ]
    with sqlite3.connect(database.path) as connection:
        connection.executemany(
            "INSERT INTO metric_points("
            "trial_id,scope,scope_id,window,metric,statistic,value,unit,formula_version,"
            "availability) VALUES (?,?,?,?,?,?,?,?,?,?)",
            rows,
        )

    with pytest.raises(ValueError, match="exceeds the supported metric fact bound"):
        read_sweep_point_evidence(database, "point", batch_size=127)
