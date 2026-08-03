from __future__ import annotations

import sqlite3

from perf_benchmark.core.models import SamplingGroupField
from perf_benchmark.core.plugins import PluginRegistry


SELECTORS = PluginRegistry("selector")
ORDERERS = PluginRegistry("orderer")


@SELECTORS.register("all")
def select_all(connection: sqlite3.Connection, _config) -> None:
    connection.execute(
        "INSERT INTO candidates(unit_id, selector_rank) "
        "SELECT unit_id, source_rank FROM eligible_units"
    )


SELECTORS.register(
    "first",
    lambda connection, config: _select_ordered(
        connection, config, "source_rank, unit_id", "1"
    ),
)
SELECTORS.register(
    "historical-earliest",
    lambda connection, config: _select_ordered(
        connection, config, "historical_start_ns, unit_id", "historical_start_ns IS NOT NULL"
    ),
)


def _select_ordered(connection: sqlite3.Connection, config, order: str, where: str) -> None:
    limit = getattr(config, "limit", None)
    if limit is None:
        limit = config.count
    if getattr(config, "limit", None) is not None and order.startswith("source_rank"):
        order = order.replace("source_rank", "stage_rank", 1)
    connection.execute(
        f"""
        INSERT INTO candidates(unit_id, selector_rank)
        SELECT unit_id, ROW_NUMBER() OVER (ORDER BY {order}) - 1
        FROM eligible_units
        WHERE {where} ORDER BY {order} LIMIT ?
        """,
        (limit,),
    )


@SELECTORS.register("input-token-range")
def select_input_token_range(connection: sqlite3.Connection, config) -> None:
    clauses, params = [], []
    if config.minimum is not None:
        clauses.append("input_tokens >= ?")
        params.append(config.minimum)
    if config.maximum is not None:
        clauses.append("input_tokens <= ?")
        params.append(config.maximum)
    connection.execute(
        "INSERT INTO candidates(unit_id, selector_rank, sample_key) "
        "SELECT unit_id, stage_rank, stage_sample_key FROM eligible_units WHERE "
        + " AND ".join(clauses),
        tuple(params),
    )


@SELECTORS.register("minimum-turn-count")
def select_minimum_turn_count(connection: sqlite3.Connection, config) -> None:
    connection.execute(
        "INSERT INTO candidates(unit_id, selector_rank, sample_key) "
        "SELECT unit_id, stage_rank, stage_sample_key FROM eligible_units WHERE turn_count >= ?",
        (config.minimum,),
    )


@SELECTORS.register("stable-random", version="stable-blake2b-v1")
def select_stable_random(connection: sqlite3.Connection, config) -> None:
    connection.execute(
        """
        INSERT INTO candidates(unit_id, selector_rank, sample_key)
        SELECT unit_id,
               ROW_NUMBER() OVER (
                 ORDER BY stable_hash(?, unit_id, 'select'), unit_id
               ) - 1,
               stable_hash(?, unit_id, 'select')
        FROM eligible_units
        ORDER BY stable_hash(?, unit_id, 'select'), unit_id
        """,
        (config.seed, config.seed, config.seed),
    )


@SELECTORS.register("random-without-replacement", version="stable-blake2b-v1")
def select_random(connection: sqlite3.Connection, config) -> None:
    connection.execute(
        """
        INSERT INTO candidates(unit_id, selector_rank, sample_key)
        SELECT unit_id,
               ROW_NUMBER() OVER (
                 ORDER BY stable_hash(?, unit_id, 'select'), unit_id
               ) - 1,
               stable_hash(?, unit_id, 'select')
        FROM eligible_units
        ORDER BY stable_hash(?, unit_id, 'select'), unit_id
        LIMIT ?
        """,
        (config.seed, config.seed, config.seed, config.count),
    )


@SELECTORS.register("per-group-quota", version="stable-blake2b-v1")
def select_per_group(connection: sqlite3.Connection, config) -> None:
    group_column = (
        "user_key" if config.group_field is SamplingGroupField.USER else "group_key"
    )
    connection.execute(
        f"""
        INSERT INTO candidates(unit_id, selector_rank, sample_key)
        SELECT unit_id, source_rank, sample_key
        FROM (
          SELECT unit_id, source_rank,
                 stable_hash(?, unit_id, 'group-select') AS sample_key,
                 ROW_NUMBER() OVER (
                   PARTITION BY {group_column}
                   ORDER BY stable_hash(?, unit_id, 'group-select'), unit_id
                 ) AS group_rank
          FROM eligible_units
          WHERE {group_column} IS NOT NULL
        )
        WHERE group_rank <= ?
        """,
        (config.seed, config.seed, config.per_group_count),
    )


@ORDERERS.register("preserve")
def order_preserved(connection: sqlite3.Connection, selection_id: str, _config) -> None:
    _insert_ordered(connection, selection_id, "c.selector_rank, c.unit_id", ())


@ORDERERS.register("historical-start-time")
def order_historical(connection: sqlite3.Connection, selection_id: str, _config) -> None:
    _insert_ordered(
        connection,
        selection_id,
        "u.historical_start_ns IS NULL, u.historical_start_ns, c.selector_rank, c.unit_id",
        (),
    )


@ORDERERS.register("random", version="stable-blake2b-v1")
def order_random(connection: sqlite3.Connection, selection_id: str, config) -> None:
    _insert_ordered(
        connection,
        selection_id,
        "stable_hash(?, c.unit_id, 'order'), c.unit_id",
        (config.seed,),
    )


ORDERERS.register("stable-random", order_random, version="stable-blake2b-v1")


@ORDERERS.register("composite", version="stable-blake2b-v1")
def order_composite(connection: sqlite3.Connection, selection_id: str, config) -> None:
    clauses = []
    params = []
    for index, key in enumerate(config.keys):
        if key.kind == "historical-start-time":
            direction = "ASC" if key.direction == "ascending" else "DESC"
            clauses.extend(
                ("u.historical_start_ns IS NULL", f"u.historical_start_ns {direction}")
            )
        elif key.kind == "stable-random":
            clauses.append(f"stable_hash(?, c.unit_id, 'order-{index}')")
            params.append(key.seed)
        else:
            raise ValueError(f"unsupported composite order key: {key.kind!r}")
    clauses.append("c.unit_id")
    _insert_ordered(connection, selection_id, ", ".join(clauses), tuple(params))


def _insert_ordered(
    connection: sqlite3.Connection,
    selection_id: str,
    order: str,
    order_params: tuple[object, ...],
) -> None:
    connection.execute(
        f"""
        INSERT INTO selection_items(selection_id, rank, unit_id, sample_key)
        SELECT ?, ROW_NUMBER() OVER (ORDER BY {order}) - 1,
               c.unit_id, c.sample_key
        FROM candidates c
        JOIN prepared.workload_units u ON u.unit_id = c.unit_id
        ORDER BY {order}
        """,
        (selection_id, *order_params, *order_params),
    )
