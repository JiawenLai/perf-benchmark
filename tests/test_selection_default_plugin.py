"""default Selection Plugin owns deterministic policy strategy (TDD seam)."""

from __future__ import annotations

import inspect

import duckdb

from perf_benchmark.datasets.selection_config import SelectionConfigModel
from perf_benchmark.plugins.selection.default import strategy


def test_default_selection_strategy_lives_in_plugin_package() -> None:
    module = inspect.getmodule(strategy.apply_default_selection_policy)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.selection.default"
    ), "selection Plugin must own apply_default_selection_policy"


def test_default_selection_policy_orders_by_source_rank_with_token_window() -> None:
    config = SelectionConfigModel.model_validate(
        {"minimum_input_tokens": 10, "maximum_input_tokens": 20}
    )
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TEMP TABLE candidates (unit_id TEXT PRIMARY KEY)"
        )
        connection.execute(
            "CREATE TEMP TABLE candidate_facts ("
            "unit_id TEXT PRIMARY KEY, source_rank BIGINT, historical_start_ns BIGINT, "
            "input_tokens BIGINT, user_key TEXT, turn_count BIGINT"
            ")"
        )
        connection.executemany(
            "INSERT INTO candidates VALUES (?)",
            [("u-low",), ("u-mid",), ("u-high",), ("u-skip",)],
        )
        connection.executemany(
            "INSERT INTO candidate_facts VALUES (?, ?, NULL, ?, NULL, 1)",
            [
                ("u-low", 2, 5),
                ("u-mid", 0, 15),
                ("u-high", 1, 18),
                ("u-skip", 3, 50),
            ],
        )
        strategy.apply_default_selection_policy(
            connection, config, required_units=None
        )
        selected = connection.execute(
            "SELECT unit_id FROM candidates ORDER BY selector_rank, unit_id"
        ).fetchall()
    assert selected == [("u-mid",), ("u-high",)]
