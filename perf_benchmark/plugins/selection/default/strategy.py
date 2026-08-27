"""Deterministic Selection strategy owned by the default Selection Plugin."""

from __future__ import annotations

from perf_benchmark.datasets.selection_config import SelectionConfigModel

CREATED_ORDER = "historical_start_ns, unit_id"
SOURCE_ORDER = "source_rank, unit_id"


def apply_default_selection_policy(
    connection,
    config: SelectionConfigModel,
    *,
    required_units: int | None,
) -> None:
    """Filter, prioritize, quota, and truncate in the fixed policy order."""

    created_count, candidate_count = connection.execute(
        "SELECT COUNT(historical_start_ns), COUNT(*) FROM candidate_facts"
    ).fetchone()
    if created_count not in {0, candidate_count}:
        raise ValueError(
            "Selection candidates must either all have created timestamps or none have them"
        )
    if config.user_quota is not None:
        missing_users = connection.execute(
            "SELECT COUNT(*) FROM candidate_facts WHERE user_key IS NULL"
        ).fetchone()[0]
        if missing_users:
            raise ValueError("selection.user_quota requires a User Key on every candidate")
    clauses: list[str] = []
    params: list[object] = []
    if config.minimum_input_tokens is not None:
        clauses.append("input_tokens >= ?")
        params.append(config.minimum_input_tokens)
    if config.maximum_input_tokens is not None:
        clauses.append("input_tokens <= ?")
        params.append(config.maximum_input_tokens)
    where = " AND ".join(clauses) or "TRUE"
    order = CREATED_ORDER if created_count == candidate_count else SOURCE_ORDER
    connection.execute("ALTER TABLE candidates RENAME TO policy_input")
    connection.execute(
        "CREATE TEMP TABLE candidates ("
        "unit_id TEXT PRIMARY KEY, selector_rank BIGINT NOT NULL, sample_key BIGINT"
        ")"
    )
    limit_clause = ""
    limit_params: tuple[object, ...] = ()
    if required_units is not None:
        limit_clause = " LIMIT ?"
        limit_params = (required_units,)
    if config.user_quota is None:
        connection.execute(
            "INSERT INTO candidates(unit_id, selector_rank) "
            "SELECT facts.unit_id, ROW_NUMBER() OVER (ORDER BY "
            f"{order}) - 1 FROM candidate_facts facts "
            "JOIN policy_input input USING (unit_id) "
            f"WHERE {where} ORDER BY {order}{limit_clause}",
            (*params, *limit_params),
        )
    else:
        connection.execute(
            "INSERT INTO candidates(unit_id, selector_rank) "
            "SELECT unit_id, priority_rank - 1 FROM ("
            f"SELECT facts.unit_id, ROW_NUMBER() OVER (ORDER BY {order}) AS priority_rank, "
            f"ROW_NUMBER() OVER (PARTITION BY facts.user_key ORDER BY {order}) AS user_rank "
            "FROM candidate_facts facts JOIN policy_input input USING (unit_id) "
            f"WHERE {where}) WHERE user_rank <= ? ORDER BY priority_rank{limit_clause}",
            (*params, config.user_quota, *limit_params),
        )
    connection.execute("DROP TABLE policy_input")


__all__ = [
    "CREATED_ORDER",
    "SOURCE_ORDER",
    "apply_default_selection_policy",
]
