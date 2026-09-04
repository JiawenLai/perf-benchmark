from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import MappingProxyType

import duckdb
import pyarrow as pa


SELECTED_SCHEMA = pa.schema(
    [
        pa.field("source_order", pa.int64(), nullable=False),
        pa.field("session_ordinal", pa.int32(), nullable=False),
        pa.field("session_id", pa.string(), nullable=False),
        pa.field("turn_id", pa.string(), nullable=False),
        pa.field("turn_order_key", pa.int64(), nullable=False),
        pa.field("turn_ordinal", pa.int32(), nullable=False),
        pa.field("input_kind", pa.string(), nullable=False),
        pa.field("context_mode", pa.string(), nullable=False),
        pa.field("request_payload_offset", pa.int64(), nullable=False),
        pa.field("request_payload_bytes", pa.int64(), nullable=False),
        pa.field("recorded_response_payload_offset", pa.int64()),
        pa.field("recorded_response_payload_bytes", pa.int64()),
        pa.field("estimated_input_tokens", pa.int32(), nullable=False),
        pa.field("reference_output_tokens", pa.int32()),
        pa.field("requested_output_tokens", pa.int32()),
        pa.field("created_at", pa.timestamp("us", tz="UTC")),
        pa.field("metadata_json", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True, slots=True)
class SelectionResult:
    """Final normalized row order selected by a Selector Plugin."""

    indices: pa.Array
    diagnostics: Mapping[str, int] = field(
        default_factory=lambda: MappingProxyType({})
    )


class SelectorPlugin(ABC):
    @abstractmethod
    def select(self, table: pa.Table) -> SelectionResult:
        raise NotImplementedError


@contextmanager
def metadata_query(table: pa.Table) -> Iterator[duckdb.DuckDBPyConnection]:
    """Expose canonical metadata plus a stable zero-based input ordinal."""

    with duckdb.connect(config={"threads": 1}) as db:
        db.register("raw_metadata", table)
        db.execute("""
            CREATE VIEW metadata AS
            SELECT *, row_number() OVER () - 1 AS input_ordinal FROM raw_metadata
        """)
        yield db


def selection_indices(
    db: duckdb.DuckDBPyConnection,
    query: str,
    parameters: Sequence[object] = (),
) -> pa.Array:
    rows = db.execute(query, parameters).fetchall()
    if any(len(row) != 1 for row in rows):
        raise TypeError("selector query must return only input_ordinal")
    return pa.array((row[0] for row in rows), type=pa.int64())


__all__ = [
    "SELECTED_SCHEMA",
    "SelectionResult",
    "SelectorPlugin",
    "metadata_query",
    "selection_indices",
]
