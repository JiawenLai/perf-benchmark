from __future__ import annotations

from perf_benchmark.pipeline.contracts.facts import ValidityRequirements, GraphCoverage

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import fields, is_dataclass
from functools import cache
from itertools import chain
import math
from pathlib import Path
import sqlite3
from typing import Any, cast

from types import MappingProxyType

import orjson

from perf_benchmark.core.models import freeze_snapshot
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, SloCheck, SloRule, TrialValidity
from perf_benchmark.pipeline.contracts.facts import (
    ComparisonPoint, LoadProfile, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.results import (
    ComparisonRecord,
    MetricPoint,
    GroupedMetricRecord,
    MetricRecord,
    MetricWindowRecord,
    RunSummary,
    StatisticMetadata,
    TrialRecord,
    ResultCursor,
    ResultChange,
    ResultPage,
    AttemptResultRecord,
    MeasurementRecord,
    MetricWindowResultRecord,
    RunRecord,
    ResultRecord,
    SessionResultRecord,
    TrialFactRecord,
    TrialResultRecord,
    TurnResultRecord,
    ScalarMetricRecord,
    FORBIDDEN_FACT_FIELDS,
)
from perf_benchmark.pipeline.contracts.saver import SaverArtifact, SaverBackend
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.saver.sqlite.schema import (
    RESULT_TABLES,
    ResultDatabase,
    validate_result_database,
)


_CHANGE_RECORDS = {
    "runs": RunRecord,
    "trials": TrialResultRecord,
    "sessions": SessionResultRecord,
    "turns": TurnResultRecord,
    "attempts": AttemptResultRecord,
    "measurements": MeasurementRecord,
    "metric_windows": MetricWindowResultRecord,
    "metric_points": MetricPoint,
    "grouped_metrics": GroupedMetricRecord,
}


def _change_record(table: str, row: sqlite3.Row) -> tuple[ResultRecord, str, str | None]:
    values = _decoded_row(row)
    run_id, trial_id = values["run_id"], values.get("trial_id")
    if values.get("scope") == "trial":
        trial_id = values["scope_id"]
    if table == "sweeps":
        record = _sweep_record(values["payload"])
    elif table == "trial_facts":
        assert trial_id is not None
        comparison = None if values["comparison_group_id"] is None else ComparisonPoint(
            values["comparison_group_id"], values["comparison_axis_name"],
            values["comparison_axis_value"], values["comparison_axis_unit"],
        )
        scheduling: dict[str, Any] = dict(values["scheduling"])
        scheduling["graph_coverage"] = tuple(GraphCoverage(**g) for g in scheduling["graph_coverage"])
        record = TrialFactRecord(TrialFact(
            trial_id, values["status"], LoadProfile(**values["load_profile"]),
            ResourceLimits(**values["resource_limits"]), comparison,
            RepetitionPlan(values["repetition_index"], values["expected_repetitions"]),
            TrialSchedulingFact(**scheduling),
            ValidityRequirements(**values["validity_requirements"]) if values["validity_requirements"] is not None else None,
            _validity(values["validity"]), values["execution_status"],
        ))
    else:
        record_type = _CHANGE_RECORDS[table]
        if table in {"runs", "trials", "sessions", "turns"}:
            values["id"] = values[table[:-1] + "_id"]
        if values.get("scenario_passed") is not None:
            values["scenario_passed"] = bool(values["scenario_passed"])
        frozen = dict(freeze_snapshot({name: values[name] for name in _field_names(record_type)}))
        if table in {"sessions", "turns", "attempts"}:
            frozen["metrics"] = MappingProxyType({name: ScalarMetricRecord(**value)
                                                 for name, value in values["metrics"].items()})
        record = record_type(**frozen)
    return record, run_id, trial_id


class SQLiteResultReader:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        validate_result_database(self.path)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            self.keys = {
                table: tuple(row[1] for row in sorted(
                    (row for row in db.execute(f"PRAGMA table_info({table})") if row[5]),
                    key=lambda row: row[5],
                )) for table in RESULT_TABLES
            }

    @property
    def location(self) -> str:
        return str(self.path)

    def _rows(self, query, params=()):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(query, params).fetchall()

    def read_changes(self, cursor=None, limit=500):
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("result page limit must be between 1 and 5000")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            identity = db.execute("SELECT database_id FROM result_identity").fetchone()[0]
            high = db.execute("SELECT coalesce(max(sequence),0) FROM result_changes").fetchone()[0]
            cursor = cursor or ResultCursor(identity)
            if cursor.database_id != identity or type(cursor.sequence) is not int or not 0 <= cursor.sequence <= high:
                raise ValueError("result cursor belongs to another database or is ahead of its commits")
            changes = db.execute(
                "SELECT c.*, CASE WHEN c.kind IN ('turns','attempts') THEN c.sequence "
                "ELSE (SELECT max(sequence) FROM result_changes "
                "WHERE kind NOT IN ('turns','attempts') AND kind=c.kind AND record_key=c.record_key) END AS version "
                "FROM result_changes c WHERE sequence>? ORDER BY sequence LIMIT ?",
                (cursor.sequence, limit),
            ).fetchall()
            grouped = defaultdict(dict)
            for change in changes:
                table, key = change["kind"], tuple(orjson.loads(change["record_key"]))
                if table not in self.keys or len(key) != len(self.keys[table]):
                    raise ValueError("invalid result change identity")
                grouped[table][key] = None
            rows = {}
            for table, identities in grouped.items():
                primary = self.keys[table]
                keys = tuple(identities)
                batch_size = min(500, db.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER) // len(primary))
                columns = ",".join(primary)
                join, select = "", "r.*"
                if table in {"turns", "attempts"}:
                    join = " JOIN sessions s ON s.session_id=r.session_id JOIN trials t ON t.trial_id=s.trial_id"
                    select += ",s.trial_id,t.run_id"
                elif table in {"sessions", "trial_facts"}:
                    join = " JOIN trials t ON t.trial_id=r.trial_id"
                    select += ",t.run_id" + (",t.status" if table == "trial_facts" else "")
                for offset in range(0, len(keys), batch_size):
                    batch = keys[offset:offset + batch_size]
                    placeholders = ",".join("(" + ",".join("?" for _ in primary) + ")" for _ in batch)
                    found = db.execute(
                        f"WITH wanted({columns}) AS (VALUES {placeholders}) "
                        f"SELECT {select} FROM {table} r JOIN wanted USING({columns}){join}",
                        tuple(chain.from_iterable(batch)),
                    ).fetchall()
                    rows.update(((table, tuple(row[name] for name in primary)), row) for row in found)
            sequence = changes[-1]["sequence"] if changes else cursor.sequence
            contract = db.execute("SELECT measurement_contract FROM artifact_meta").fetchone()[0]
        # Release the read snapshot before decoding/freezing; each identity is decoded once per page.
        values = {key: _change_record(key[0], row) for key, row in rows.items()}
        output = tuple(ResultChange(
            change["sequence"], key := tuple(orjson.loads(change["record_key"])),
            values[change["kind"], key][0], change["version"], *values[change["kind"], key][1:],
        ) for change in changes)
        return ResultPage(output, ResultCursor(identity, sequence), high, contract)

    def summary(self, run_id: str) -> RunSummary:
        rows = self._rows(
            """
            SELECT run_id, name, status, error,
              (SELECT count(*) FROM trials WHERE run_id=r.run_id) AS trial_count,
              (SELECT count(*) FROM sessions s JOIN trials t USING(trial_id)
               WHERE t.run_id=r.run_id) AS session_count,
              (SELECT count(*) FROM turns u JOIN sessions s USING(session_id)
               JOIN trials t USING(trial_id) WHERE t.run_id=r.run_id) AS turn_count,
              (SELECT count(*) FROM metric_points WHERE run_id=r.run_id) AS metric_count
            FROM runs r WHERE run_id=?
        """,
            [run_id],
        )
        if not rows:
            raise ValueError(f"run not found: {run_id}")
        return RunSummary(**dict(rows[0]))

    def run_record(self, run_id: str) -> RunRecord:
        rows = self._rows("SELECT * FROM runs WHERE run_id=?", (run_id,))
        if not rows:
            raise ValueError(f"run not found: {run_id}")
        row = dict(rows[0])
        row["id"] = row.pop("run_id")
        row["counts"] = _json_object(row.pop("counts_json"))
        return RunRecord(**row)

    def measurements(self, run_id, *, scope, scope_id):
        return {row["name"]: orjson.loads(row["value_json"]) for row in self._rows(
            "SELECT name,value_json FROM measurements WHERE run_id=? AND scope=? AND scope_id=?",
            (run_id, scope, scope_id),
        )}

    def metric_series(self, run_id, *, trial_id, metric, start_ns, end_ns, limit=10000):
        if type(limit) is not int or not 1 <= limit <= 10000:
            raise ValueError("metric series limit must be between 1 and 10000")
        if type(start_ns) is not int or type(end_ns) is not int or start_ns > end_ns:
            raise ValueError("invalid metric series time bounds")
        where = "p.run_id=? AND p.scope='trial' AND p.window LIKE 'timeline:%' AND p.metric=? AND w.end_ns>? AND w.start_ns<?"
        params = [run_id, metric, start_ns, end_ns]
        if trial_id is not None:
            where += " AND p.scope_id=?"
            params.append(trial_id)
        join = "metric_points p JOIN metric_windows w USING(run_id,scope,scope_id,window)"
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total = db.execute(f"SELECT count(*) FROM {join} WHERE {where}", params).fetchone()[0]
            rows = db.execute(
                f"SELECT p.*,w.start_ns,w.end_ns FROM {join} WHERE {where} "
                "ORDER BY w.start_ns,p.scope_id,p.statistic LIMIT ?", [*params, limit],
            ).fetchall()
        return {"items": tuple(dict(row) for row in rows), "total": total}

    def request_page(self, run_id, *, scope="turn", trial_id=None, turn_id=None, status=None,
                     offset=0, limit=50, from_ms=None, to_ms=None, sampled_only=False, session_id=None):
        if scope not in {"turn", "attempt"}:
            raise ValueError("request scope must be turn or attempt")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid request page bounds")
        if any(value is not None and type(value) is not int for value in (from_ms, to_ms)):
            raise ValueError("request time bounds must be integer Unix milliseconds")
        if from_ms is not None and to_ms is not None and from_ms > to_ms:
            raise ValueError("request time range is reversed")
        table = "turns" if scope == "turn" else "attempts"
        joins = f"FROM {table} q JOIN sessions s USING(session_id) JOIN trials t USING(trial_id)"
        turn = "q"
        if scope == "attempt":
            joins += " LEFT JOIN turns u ON u.turn_id=q.turn_id"
            turn = "u"
        identity = (f",t.ordinal AS trial_ordinal,s.ordinal AS session_ordinal,{turn}.ordinal AS turn_ordinal"
                    + "," + ",".join(
                        f"json_extract({turn}.metadata_json,'$.{key}') AS {key}"
                        for key in ("source_order", "source_session_id", "source_turn_id", "source_branch_id")))
        conditions, params = ["t.run_id=?"], [run_id]
        if type(sampled_only) is not bool:
            raise ValueError("sampled_only must be boolean")
        if sampled_only:
            trace = "$.request.trace_context.sampled" if scope == "turn" else "$.trace_context.sampled"
            conditions.append(f"json_extract(q.measurements_json,'{trace}')=1")
        for column, value in (("t.trial_id", trial_id), ("q.turn_id", turn_id), ("q.status", status), ("q.session_id", session_id)):
            if value is not None:
                conditions.append(f"{column}=?")
                params.append(value)
        observation = self.measurements(run_id, scope="run", scope_id=run_id).get("observation", {})
        clock = observation.get("clock")
        if scope == "turn":
            start = "COALESCE(json_extract(q.measurements_json,'$.total_started_ns'),json_extract(q.measurements_json,'$.lifecycle.started_ns'))"
            end = "json_extract(q.measurements_json,'$.lifecycle.completed_ns')"
        else:
            start = "COALESCE(json_extract(q.measurements_json,'$.admitted_ns'),json_extract(q.measurements_json,'$.started_ns'))"
            end = "json_extract(q.measurements_json,'$.result_ready_ns')"
        for expression, operator, value in ((end, ">=", from_ms), (start, "<=", to_ms)):
            if value is None:
                continue
            if clock:
                conditions.append(f"{expression}{operator}?")
                params.append(value * 1_000_000 - clock["unix_ns"] + clock["monotonic_ns"])
            elif scope == "turn":
                column = "finished_at" if operator == ">=" else "started_at"
                conditions.append(f"julianday(q.{column}){operator}julianday(?,'unixepoch')")
                params.append(value / 1000)
            else:
                raise ValueError("Attempt time filtering requires a persisted clock anchor")
        where = " WHERE " + " AND ".join(conditions)
        order = "t.ordinal,s.ordinal," + ("q.ordinal,q.turn_id" if scope == "turn" else "q.turn_id,q.attempt")
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total = db.execute("SELECT count(*) " + joins + where, params).fetchone()[0]
            rows = db.execute(
                "SELECT q.*,s.trial_id" + identity + " " + joins + where + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return {"total": total, "items": tuple(_decoded_row(row) for row in rows)}

    def trials(self, run_id: str) -> tuple[TrialRecord, ...]:
        rows = self._rows(
            """
            SELECT t.trial_id,t.name,t.ordinal,t.status,t.error,t.started_at,t.finished_at,
                   t.parameters_json AS parameters,t.metadata_json AS metadata,
                   t.session_count,t.turn_count,
                   f.load_profile_json,f.resource_limits_json,
                   f.comparison_group_id,f.comparison_axis_name,
                   f.comparison_axis_value_json,f.comparison_axis_unit,
                   f.repetition_index,f.expected_repetitions,f.scheduling_json,f.validity_requirements_json,f.validity_json,f.execution_status
            FROM trials t LEFT JOIN trial_facts f USING(trial_id)
            WHERE t.run_id=? ORDER BY t.ordinal
        """,
            [run_id],
        )
        output = []
        for row in rows:
            comparison: ComparisonRecord | None = None
            if row["comparison_group_id"] is not None:
                comparison = {
                    "group_id": row["comparison_group_id"],
                    "axis_name": row["comparison_axis_name"],
                    "axis_value": orjson.loads(row["comparison_axis_value_json"]),
                    "axis_unit": row["comparison_axis_unit"],
                }
            output.append(
                TrialRecord(
                    trial_id=row["trial_id"],
                    name=row["name"],
                    ordinal=row["ordinal"],
                    status=row["status"],
                    error=row["error"],
                    started_at=row["started_at"],
                    finished_at=row["finished_at"],
                    parameters=_json_object(row["parameters"]),
                    metadata=_json_object(row["metadata"]),
                    session_count=row["session_count"],
                    turn_count=row["turn_count"],
                    load_profile=(
                        _json_object(row["load_profile_json"])
                        if row["load_profile_json"] is not None
                        else None
                    ),
                    resource_limits=(
                        _json_object(row["resource_limits_json"])
                        if row["resource_limits_json"] is not None
                        else None
                    ),
                    comparison=comparison,
                    repetition=(
                        {
                            "index": row["repetition_index"],
                            "expected": row["expected_repetitions"],
                        }
                        if row["repetition_index"] is not None
                        else None
                    ),
                    validity_requirements=_json_object(row["validity_requirements_json"]) if row["validity_requirements_json"] is not None else None,
                    validity=_json_object(row["validity_json"]) if row["validity_json"] is not None else None,
                    execution_status=row["execution_status"],
                    scheduling=(
                        _json_object(row["scheduling_json"])
                        if row["scheduling_json"] is not None
                        else None
                    ),
                )
            )
        return tuple(output)

    def run_ids(self) -> tuple[str, ...]:
        return tuple(row[0] for row in self._rows("SELECT run_id FROM runs ORDER BY rowid"))

    def turn_records(self, run_id: str) -> tuple[dict[str, Any], ...]:
        rows = self._rows(
            "SELECT t.*,s.trial_id FROM turns t JOIN sessions s USING(session_id) "
            "JOIN trials r USING(trial_id) WHERE r.run_id=? ORDER BY r.ordinal,s.ordinal,t.ordinal",
            [run_id],
        )
        return tuple(_decoded_row(row) for row in rows)

    def attempt_records(self, run_id):
        rows = self._rows(
            """
            SELECT a.* FROM attempts a JOIN sessions s USING(session_id)
            JOIN trials t USING(trial_id) WHERE t.run_id=?
            ORDER BY t.ordinal, s.ordinal, a.turn_id, a.attempt
        """,
            (run_id,),
        )
        return tuple(_decoded_row(row) for row in rows)

    def metric_windows(
        self, run_id: str, *, scope: str, scope_id: str
    ) -> tuple[MetricWindowRecord, ...]:
        return tuple(
            map(
                lambda row: MetricWindowRecord(**dict(row)),
                self._rows(
                    """
            SELECT window,start_ns,end_ns,duration_s,availability,unavailable_reason
            FROM metric_windows WHERE run_id=? AND scope=? AND scope_id=?
            ORDER BY CASE window WHEN 'overall' THEN 0 WHEN 'last30s' THEN 1
              WHEN 'drop_first_20pct' THEN 2 WHEN 'steady_occupancy' THEN 3
              WHEN 'steady_strip_10pct' THEN 4 ELSE 5 END, window
        """,
                    [run_id, scope, scope_id],
                ),
            )
        )

    def metric_points(
        self,
        run_id: str,
        *,
        scope: str,
        scope_id: str,
        window: str,
        names: Collection[str] | None = None,
    ) -> Mapping[str, MetricRecord]:
        params: list[object] = [run_id, scope, scope_id, window]
        where = "run_id=? AND scope=? AND scope_id=? AND window=?"
        if names:
            ordered = tuple(sorted(set(names)))
            where += f" AND metric IN ({','.join('?' for _ in ordered)})"
            params.extend(ordered)
        rows = self._rows(
            "SELECT metric,statistic,value,unit,formula_version,"
            "availability,unavailable_reason,source,valid_sample_count,"
            "expected_sample_count,missing_sample_count FROM metric_points "
            f"WHERE {where} ORDER BY metric,statistic",
            params,
        )
        result: dict[str, MetricRecord] = {}
        for row in rows:
            metric, statistic, value, unit, version = row[:5]
            availability, reason, source = row[5:8]
            if metric not in result:
                result[metric] = MetricRecord(
                    unit=str(unit),
                    formula_version=str(version),
                    availability="unavailable",
                    unavailable_reason=(str(reason) if reason is not None else None),
                    source=str(source) if source is not None else None,
                    statistics={},
                    statistic_metadata={},
                )
            point = result[metric]
            point["statistics"][statistic] = value
            point["statistic_metadata"][statistic] = StatisticMetadata(
                unit=str(unit),
                availability=str(availability),
                unavailable_reason=(str(reason) if reason is not None else None),
                source=str(source) if source is not None else None,
                valid_sample_count=row[8],
                expected_sample_count=row[9],
                missing_sample_count=row[10],
            )
            if availability == "available":
                point["availability"] = "available"
                point["unavailable_reason"] = None
        return result

    def sweep_records(self, run_id: str) -> tuple[SweepRecord, ...]:
        return tuple(_sweep_record(orjson.loads(row[0])) for row in self._rows(
            "SELECT payload_json FROM sweeps WHERE run_id=? ORDER BY sequence", (run_id,),
        ))

    def grouped_metrics(self, run_id: str, trial_id: str) -> tuple[GroupedMetricRecord, ...]:
        return tuple(cast(GroupedMetricRecord, _change_record("grouped_metrics", row)[0]) for row in self._rows(
            "SELECT * FROM grouped_metrics WHERE run_id=? AND trial_id=? "
            "ORDER BY window,dimensions_json,metric", (run_id, trial_id),
        ))

    def comparison_points(self, run_id: str) -> tuple[ComparisonRecord, ...]:
        stored = {
            row[0]
            for row in self._rows(
                "SELECT DISTINCT scope_id FROM metric_points "
                "WHERE run_id=? AND scope='comparison'",
                [run_id],
            )
        }
        ordered: dict[str, ComparisonRecord] = {}
        for trial in self.trials(run_id):
            point = trial["comparison"]
            if point is None or point["group_id"] not in stored:
                continue
            record = ComparisonRecord(**point)
            previous = ordered.setdefault(point["group_id"], record)
            if previous != record:
                raise RuntimeError(
                    f"inconsistent comparison definition: {point['group_id']}"
                )
        return tuple(ordered.values())


class _SQLiteBackend:
    def __init__(self, path: Path, run: RunRecord) -> None:
        self.path, self.run = path, run
        self.connection: sqlite3.Connection | None = None

    @property
    def artifact(self) -> SaverArtifact:
        return SaverArtifact("database", str(self.path))

    def open(self) -> None:
        self.connection = ResultDatabase(self.path).connect()
        self.connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            _encode_row(_run_row(self.run)),
        )
        self.connection.commit()
        self.statements = {}
        for kind, table in (
            ("sweep", "sweeps"),
            ("trial", "trials"),
            ("trial_fact", "trial_facts"),
            ("session", "sessions"),
            ("turn", "turns"),
            ("attempt", "attempts"),
            ("measurement", "measurements"),
            ("window", "metric_windows"),
            ("point", "metric_points"),
            ("group", "grouped_metrics"),
        ):
            columns = self.connection.execute(f"PRAGMA table_info({table})").fetchall()
            placeholders = ",".join("?" for _ in columns)
            primary = ",".join(column[1] for column in columns if column[5])
            updates = ",".join(
                f"{column[1]}=excluded.{column[1]}" for column in columns if not column[5]
            )
            # REPLACE deletes parent rows and scans their already-persisted children.
            self.statements[kind] = (
                f"INSERT INTO {table} VALUES ",
                f"({placeholders})",
                f" ON CONFLICT({primary}) DO UPDATE SET {updates}",
            )

    def write_batch(self, records: Sequence[ResultRecord]) -> None:
        rows: dict[str, list[tuple]] = defaultdict(list)
        for item in records:
            kind, payload = _database_row(self.run.id, item)
            rows[kind].append(_encode_row(payload, kind))
        assert self.connection is not None
        with self.connection:
            for kind, (prefix, placeholders, suffix) in self.statements.items():
                if rows[kind]:
                    statement = prefix + ",".join([placeholders] * len(rows[kind])) + suffix
                    self.connection.execute(statement, tuple(chain.from_iterable(rows[kind])))

    def finalize(self, run: RunRecord) -> SQLiteResultReader:
        assert self.connection is not None
        with self.connection:
            self.connection.execute(
                "UPDATE runs SET name=?,status=?,created_at=?,preparing_at=?,started_at=?,"
                "finished_at=?,error=?,counts_json=? WHERE run_id=?",
                _encode_row((*_run_row(run)[1:], run.id)),
            )
        return SQLiteResultReader(self.path)

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()


def parse_settings(settings: dict) -> dict:
    unknown = set(settings) - {"path"}
    if unknown:
        raise ValueError(f"unknown sqlite saver setting: {sorted(unknown)[0]}")
    value = settings.get("path")
    if not isinstance(value, str) or not value:
        raise ValueError("saver path is required")
    return {"path": value}


@register_plugin(
    stage="saver",
    name="sqlite",
    description="Persist windowed Trial and comparison metrics",
    settings_parser=parse_settings,
)
class SQLiteSaver:
    @staticmethod
    def open_reader(location: str):
        return SQLiteResultReader(Path(location).resolve())

    def __init__(self, settings) -> None:
        self.path = str(settings["path"])

    def create_backend(self, run: RunRecord, ctx: SaverContext) -> SaverBackend:
        path = Path(self.path).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        return _SQLiteBackend(path, run)


def _run_row(run: RunRecord) -> tuple:
    return (
        run.id,
        run.name,
        run.status,
        run.created_at,
        run.preparing_at,
        run.started_at,
        run.finished_at,
        run.error,
        run.counts,
    )


def _database_row(run_id: str, item: ResultRecord) -> tuple[str, tuple]:
    if isinstance(item, GroupedMetricRecord):
        return "group", (run_id, *(getattr(item, name) for name in _field_names(type(item))))
    if isinstance(item, SweepRecord):
        return "sweep", (item.run_id, item.sequence, _json_text(item))
    if isinstance(item, TrialResultRecord):
        return "trial", (
            item.id,
            item.run_id,
            item.name,
            item.ordinal,
            item.status,
            item.parameters,
            item.metadata,
            item.started_at,
            item.finished_at,
            item.error,
            item.session_count,
            item.turn_count,
            item.succeeded_turns,
            item.failed_or_cancelled_turns,
        )
    if isinstance(item, TrialFactRecord):
        fact = item.fact
        comparison = fact.comparison
        return "trial_fact", (
            fact.trial_id,
            fact.load_profile,
            fact.resource_limits,
            comparison.group_id if comparison is not None else None,
            comparison.axis_name if comparison is not None else None,
            _json_text(comparison.axis_value) if comparison is not None else None,
            comparison.axis_unit if comparison is not None else None,
            fact.repetition.index,
            fact.repetition.expected,
            fact.scheduling,
            fact.validity_requirements,
            fact.validity,
            fact.execution_status,
        )
    if isinstance(item, SessionResultRecord):
        return "session", tuple(getattr(item, name) for name in _field_names(type(item)))
    if isinstance(item, TurnResultRecord):
        return "turn", tuple(getattr(item, name) for name in _field_names(type(item)))
    if isinstance(item, AttemptResultRecord):
        return "attempt", tuple(getattr(item, name) for name in _field_names(type(item)))
    if isinstance(item, MeasurementRecord):
        return "measurement", (
            item.run_id,
            item.scope,
            item.scope_id,
            item.name,
            _json_text(item.value),
        )
    if isinstance(item, MetricWindowResultRecord):
        return "window", tuple(getattr(item, name) for name in _field_names(type(item)))
    if isinstance(item, MetricPoint):
        return "point", (
            run_id,
            *(getattr(item, name) for name in _field_names(type(item))),
        )
    raise TypeError(f"unsupported Saver record: {type(item).__name__}")


@cache
def _metric_column(kind):
    record = {"session": SessionResultRecord, "turn": TurnResultRecord, "attempt": AttemptResultRecord}.get(kind)
    return _field_names(record).index("metrics") if record is not None else None


# Schema 17 fixed layout; only the SQLite boundary uses positional metrics.
_METRIC_FIELDS = ("unit", "availability", "unavailable_reason", "source", "statistics", "formula_version")


def _encode_metrics(metrics):
    _validate_value(metrics)
    values = {}
    for name, metric in metrics.items():
        if type(metric) is not ScalarMetricRecord:
            raise TypeError("persisted metrics require ScalarMetricRecord")
        values[name] = (metric.unit, metric.availability, metric.unavailable_reason,
                        metric.source, metric.statistics, metric.formula_version)
    return _json_dump(values)


def _decode_metrics(value):
    metrics = orjson.loads(value)
    result = {}
    for name, fields_ in metrics.items():
        if type(fields_) is not list or len(fields_) != len(_METRIC_FIELDS):
            raise ValueError("invalid schema 17 scalar metric layout")
        result[name] = dict(zip(_METRIC_FIELDS, fields_))
    return result


def _encode_row(row: tuple, kind=None) -> tuple:
    values = []
    metric_column = _metric_column(kind)
    for index, value in enumerate(row):
        if index == metric_column:
            value = _encode_metrics(value)
        elif _validate_value(value):
            value = _json_dump(value)
        values.append(value)
    return tuple(values)


def _json_text(value: object) -> str:
    _validate_value(value)
    return _json_dump(value)


def _json_dump(value):
    # Adapt only the container currently visited by orjson; do not materialize
    # another recursive dict/list tree before encoding immutable records.
    return orjson.dumps(value, default=_json_container,
                        option=orjson.OPT_SORT_KEYS | orjson.OPT_PASSTHROUGH_DATACLASS).decode()


def _json_container(value):
    if isinstance(value, tuple):
        return list(value)
    if type(value) is MappingProxyType:
        return value.copy()
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value):
        return {name: getattr(value, name) for name in _field_names(type(value))}
    raise TypeError(f"fact contains unsupported {type(value).__name__}")


@cache
def _field_names(kind):
    # SQL column order is explicit, independent of dataclass inheritance order.
    if kind is MetricWindowResultRecord:
        return ("run_id", "scope", "scope_id", "window", "start_ns", "end_ns",
                "duration_s", "availability", "unavailable_reason")
    if kind is SessionResultRecord:
        return ("id", "trial_id", "ordinal", "status", "started_at", "finished_at", "error",
                "metadata", "measurements", "metrics", "turn_count")
    if kind is TurnResultRecord:
        return ("id", "session_id", "ordinal", "status", "started_at", "finished_at", "error",
                "estimated_input_tokens", "reference_output_tokens", "requested_output_tokens",
                "usage", "measurements", "metrics", "metadata", "scenario_passed")
    return tuple(item.name for item in fields(kind))


def _validate_value(value):
    """Validate facts without allocating a second JSON container tree."""
    kind = type(value)
    if kind is ScalarMetricRecord:
        return True
    if value is None or kind is bool or kind is int:
        return
    if isinstance(value, str):
        if len(value) > 4096:
            raise ValueError("fact string exceeds 4096 characters")
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("fact contains a non-finite number")
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_value(item)
        return True
    if kind is dict or kind is MappingProxyType or isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("fact keys must be strings")
            if key.lower() in FORBIDDEN_FACT_FIELDS:
                raise ValueError(f"fact contains body field or credential: {key.lower()}")
            _validate_value(item)
        return True
    if is_dataclass(value):
        for name in _field_names(type(value)):
            _validate_value(getattr(value, name))
        return True
    if isinstance(value, int):
        return
    raise TypeError(f"fact contains unsupported {type(value).__name__}")


def _decoded_row(row):
    return {
        key[:-5] if key.endswith("_json") else key:
        _decode_metrics(row[key]) if key == "metrics_json" else
        orjson.loads(row[key]) if key.endswith("_json") and row[key] is not None else row[key]
        for key in row.keys()
    }


def _json_object(value: str) -> dict[str, Any]:
    decoded = orjson.loads(value)
    if not isinstance(decoded, dict):
        raise TypeError("stored JSON value must be an object")
    return decoded


__all__ = [
    "SQLiteResultReader",
    "SQLiteSaver",
    "parse_settings",
]


def _validity(value):
    if value is None:
        return None
    return TrialValidity(value["trial_id"], value["execution_status"], value["status"],
                         tuple(value["reasons"]),
                         tuple((name, number, unit) for name, number, unit in value["observations"]))


def _sweep_record(value: dict[str, Any]) -> SweepRecord:
    value = dict(value)
    checks = []
    for item in value["checks"]:
        item = dict(item)
        item["rule"] = SloRule(**item["rule"])
        checks.append(SloCheck(**item))
    value["checks"] = tuple(checks)
    value["validity"] = tuple(_validity(item) for item in value["validity"])
    value["trial_ids"] = tuple(value["trial_ids"])
    value["definition"] = freeze_snapshot(value["definition"])
    return SweepRecord(**value)
