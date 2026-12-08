from __future__ import annotations

from perf_benchmark.pipeline.contracts.facts import AgentXReplayFact, ValidityRequirements, GraphCoverage

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from itertools import chain
from pathlib import Path
import math
import sqlite3
from typing import Any, cast

from types import MappingProxyType

import orjson

from perf_benchmark.plugins.saver.sqlite.encoding import _json_text, _json_dump, _field_names, _validate_value
from perf_benchmark.plugins.saver.sqlite.entities import EntityStore, decode_entities, entity_select
from perf_benchmark.plugins.saver.sqlite.layout import ENTITY_TABLES
from perf_benchmark.plugins.saver.sqlite.metric_codec import restore_metrics, restore_turn_metrics
from perf_benchmark.plugins.saver.sqlite import summaries
from perf_benchmark.plugins.saver.sqlite import response_quality
from perf_benchmark.pipeline.contracts.response_quality import ResponseQualityFact
from perf_benchmark.core.models import freeze_snapshot
from perf_benchmark.pipeline.contracts.sweep import SweepRecord, SloCheck, SloRule, TrialValidity
from perf_benchmark.pipeline.contracts.facts import (
    ComparisonPoint, LoadProfile, RampHoldPlan, RepetitionPlan, ResourceLimits, TrialFact, TrialSchedulingFact,
)
from perf_benchmark.pipeline.contracts.results import (
    ComparisonRecord,
    RecordPage,
    MetricPoint,
    GroupedMetricRecord,
    MetricRecord,
    MetricWindowRecord,
    RunSummary,
    StatisticMetadata,
    TrialRecord,
    ResultUpdateCursor,
    ResultUpdate,
    ResultCommit,
    ResultUpdatePage,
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
)
from perf_benchmark.pipeline.contracts.saver import SaverArtifact, SaverBackend
from perf_benchmark.pipeline.context import SaverContext
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.saver.sqlite.schema import (
    RESULT_TABLES,
    ResultDatabase,
    validate_result_database,
)


_RESULT_RECORDS = {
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


def _result_record(table: str, row: sqlite3.Row) -> tuple[ResultRecord, str, str | None]:
    values = _decoded_row(row)
    run_id, trial_id = values["run_id"], values.get("trial_id")
    if values.get("scope") == "trial":
        trial_id = values["scope_id"]
    if table == "sweeps":
        record = _sweep_record(values["payload"])
    elif table == "response_quality":
        record = response_quality.decode(values)
    elif table == "trial_facts":
        assert trial_id is not None
        comparison = None if values["comparison_group_id"] is None else ComparisonPoint(
            values["comparison_group_id"], values["comparison_axis_name"],
            values["comparison_axis_value"], values["comparison_axis_unit"],
        )
        scheduling: dict[str, Any] = dict(values["scheduling"])
        scheduling["graph_coverage"] = tuple(GraphCoverage(**g) for g in scheduling["graph_coverage"])
        if scheduling.get("agentx") is not None:
            scheduling["agentx"] = AgentXReplayFact(**scheduling["agentx"])
        profile = dict(values["load_profile"])
        if profile["load"] is not None:
            profile["load"] = RampHoldPlan(**profile["load"])
        record = TrialFactRecord(TrialFact(
            trial_id, values["status"], LoadProfile(**profile),
            ResourceLimits(**values["resource_limits"]), comparison,
            RepetitionPlan(values["repetition_index"], values["expected_repetitions"]),
            TrialSchedulingFact(**scheduling),
            ValidityRequirements(**values["validity_requirements"]) if values["validity_requirements"] is not None else None,
            _validity(values["validity"]), values["execution_status"],
        ))
    else:
        record_type = _RESULT_RECORDS[table]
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
            self.keys = {table: tuple(r[1] for r in sorted(
                (r for r in db.execute(f'PRAGMA table_info({table})') if r[5]), key=lambda r: r[5]))
                for table in RESULT_TABLES}
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            self.entity_columns = {table: tuple(r[1] for r in db.execute(f"PRAGMA table_info({table})"))
                                   for table in ENTITY_TABLES}
        self.keys.update(sessions=('session_id',), turns=('turn_id',), attempts=('turn_id', 'attempt'))

    @property
    def location(self) -> str:
        return str(self.path)

    def _rows(self, query, params=()):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(summaries.query_prefix(query) + query, params).fetchall()

    def inspection_summary(self, run_id, *, trial_id=None):
        from .inspections import summary
        return summary(self, run_id, trial_id)

    def inspection_page(self, run_id, *, trial_id=None, offset=0, limit=50) -> RecordPage:
        from .inspections import page
        return page(self, run_id, trial_id, offset, limit)

    def quality_page(self, run_id, **filters):
        from .archive import detail_lease
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            return response_quality.page(db, run_id, **filters)

    def quality_summary(self, run_id, *, trial_id=None):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            return response_quality.summary(db, run_id, trial_id=trial_id)

    def read_updates(self, cursor=None, limit=500):
        from .archive import detail_lease
        if type(limit) is not int or not 1 <= limit <= 5000:
            raise ValueError("result page limit must be between 1 and 5000")
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            identity = db.execute("SELECT database_id FROM result_identity").fetchone()[0]
            high = db.execute("SELECT revision FROM result_state WHERE id=1").fetchone()[0]
            cursor = cursor or ResultUpdateCursor(identity)
            if (cursor.database_id != identity or type(cursor.revision) is not int or not 0 <= cursor.revision <= high
                    or type(cursor.entity_kind) is not int or not -1 <= cursor.entity_kind <= len(RESULT_TABLES)
                    or type(cursor.internal_record_id) is not int or cursor.internal_record_id < 0):
                raise ValueError("result cursor belongs to another database or is ahead of its commits")
            selections, params = [], []
            for kind, table in enumerate(RESULT_TABLES):
                selections.append(f"SELECT revision,{kind} AS kind,rowid AS record_id FROM {table} "
                    "WHERE revision>=? AND revision<=? AND (revision,?,rowid)>(?,?,?)")
                params.extend((cursor.revision, high, kind, cursor.revision, cursor.entity_kind, cursor.internal_record_id))
            updates = db.execute("SELECT * FROM (" + " UNION ALL ".join(selections) + ") "
                "ORDER BY revision,kind,record_id LIMIT ?", (*params, limit + 1)).fetchall()
            caught_up = len(updates) <= limit
            updates = updates[:limit]
            grouped = defaultdict(set)
            for update in updates:
                grouped[RESULT_TABLES[update['kind']]].add(update['record_id'])
            rows = {}
            for table, identities in grouped.items():
                select, source = entity_select(table) if table in ENTITY_TABLES else summaries.select(table)
                if table == 'trial_facts':
                    source += ' JOIN trials t USING(trial_id)'
                    select += ',t.run_id,t.status'
                for offset in range(0, len(identities), 400):
                    batch = tuple(identities)[offset:offset + 400]
                    found = db.execute(f"SELECT r.rowid AS _record_id,{select} {source} "
                        f"WHERE r.rowid IN ({','.join('?' for _ in batch)})", batch).fetchall()
                    decoded = decode_entities(db, table, found) if table in ENTITY_TABLES else [dict(r) for r in found]
                    rows.update(((table, row['_record_id']), row) for row in decoded)
            if caught_up:
                next_cursor = ResultUpdateCursor(identity, high, len(RESULT_TABLES), 0)
            elif updates:
                last = updates[-1]
                next_cursor = ResultUpdateCursor(identity, last['revision'], last['kind'], last['record_id'])
            else:
                next_cursor = cursor
            contract = db.execute("SELECT measurement_contract FROM artifact_meta").fetchone()[0]
        values = {key: _result_record(key[0], row) for key, row in rows.items()}
        output = []
        for update in updates:
            table = RESULT_TABLES[update['kind']]
            key = table, update['record_id']
            record, run_id, trial_id = values[key]
            output.append(ResultUpdate(update['revision'], update['kind'], update['record_id'],
                tuple(rows[key][name] for name in self.keys[table]), record, run_id, trial_id))
        return ResultUpdatePage(tuple(output), next_cursor, high, caught_up, contract)

    def summary(self, run_id: str) -> RunSummary:
        rows = self._rows(
            """
            SELECT run_id, name, status, error,
              (SELECT count(*) FROM trials WHERE run_id=r.run_id) AS trial_count,
              (SELECT count(*) FROM sessions s JOIN trials t USING(trial_id)
               WHERE t.run_id=r.run_id) AS session_count,
              (SELECT count(*) FROM turns u JOIN turn_keys k ON k.id=u.id JOIN sessions s ON s.id=k.session_key
               JOIN trials t USING(trial_id) WHERE t.run_id=r.run_id) AS turn_count,
              (SELECT count(*) FROM metric_points WHERE run_id=r.run_id) AS metric_count
            FROM runs r WHERE run_id=?
        """,
            [run_id],
        )
        if not rows:
            raise ValueError(f"run not found: {run_id}")
        return RunSummary(**dict(rows[0]))

    def run_record(self, run_id: str, *, include_committed_counts: bool = False) -> RunRecord:
        rows = self._rows("SELECT * FROM runs WHERE run_id=?", (run_id,))
        if not rows:
            raise ValueError(f"run not found: {run_id}")
        row = dict(rows[0])
        row["id"] = row.pop("run_id")
        row["counts"] = _json_object(row.pop("counts_json"))
        row.pop("revision", None)
        if include_committed_counts and row["status"] not in {"succeeded", "failed", "cancelled"}:
            from .archive import detail_lease

            with detail_lease(self.path):
                outcomes = self._rows("""
                    SELECT u.status, count(*) AS n FROM turns u
                    JOIN turn_keys k ON k.id=u.id JOIN sessions s ON s.id=k.session_key
                    JOIN trials t ON t.trial_id=s.trial_id
                    WHERE t.run_id=? AND u.status IN ('succeeded','failed','cancelled')
                    GROUP BY u.status
                """, (run_id,))
            counts = {outcome["status"]: outcome["n"] for outcome in outcomes}
            row["counts"].update({f"{status}_turns": counts.get(status, 0)
                                  for status in ("succeeded", "failed", "cancelled")})
        return RunRecord(**row)

    def measurements(self, run_id, *, scope, scope_id):
        return {row["name"]: orjson.loads(row["value_json"]) for row in self._rows(
            "SELECT name,value_json FROM measurements WHERE run_id=? AND scope=? AND scope_id=?",
            (run_id, scope, scope_id),
        )}

    def metric_series(self, run_id, *, trial_id, metric, start_ns, end_ns, statistics=None, limit=10000):
        if type(limit) is not int or not 1 <= limit <= 80000:
            raise ValueError("metric series limit must be between 1 and 80000")
        if type(start_ns) is not int or type(end_ns) is not int or start_ns > end_ns:
            raise ValueError("invalid metric series time bounds")
        if statistics is not None:
            statistics = tuple(dict.fromkeys(statistics))
            if not statistics:
                return {"items": (), "total": 0}
        where = "p.run_id=? AND p.scope='trial' AND p.window LIKE 'timeline:%' AND p.metric=? AND w.end_ns>? AND w.start_ns<?"
        params = [run_id, metric, start_ns, end_ns]
        if trial_id is not None:
            where += " AND p.scope_id=?"
            params.append(trial_id)
        if statistics is not None:
            where += f" AND p.statistic IN ({','.join('?' for _ in statistics)})"
            params.extend(statistics)
        join = "metric_points p JOIN metric_windows w USING(run_id,scope,scope_id,window)"
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            total = db.execute(f"SELECT count(*) FROM {join} WHERE {where}", params).fetchone()[0]
            rows = db.execute(
                summaries.query_prefix(join) + f"SELECT p.*,w.start_ns,w.end_ns FROM {join} WHERE {where} "
                "ORDER BY w.start_ns,p.scope_id,p.statistic LIMIT ?", [*params, limit],
            ).fetchall()
        return {"items": tuple({k: v for k, v in dict(row).items() if k not in {"revision", "definition_id", "rowid"}}
                               for row in rows), "total": total}

    def request_page(self, run_id, *, scope="turn", trial_id=None, turn_id=None, status=None,
                     offset=0, limit=50, from_ms=None, to_ms=None, sampled_only=False, session_id=None, detail=True,
                     order_by="ordinal"):
        if scope not in {"turn", "attempt"}:
            raise ValueError("request scope must be turn or attempt")
        if order_by not in {"ordinal", "e2e_desc"} or (order_by == "e2e_desc" and scope != "turn"):
            raise ValueError("request ordering must be ordinal or final-Turn e2e_desc")
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid request page bounds")
        if any(value is not None and type(value) is not int for value in (from_ms, to_ms)):
            raise ValueError("request time bounds must be integer Unix milliseconds")
        if from_ms is not None and to_ms is not None and from_ms > to_ms:
            raise ValueError("request time range is reversed")
        table = "turns" if scope == "turn" else "attempts"
        select, joins = entity_select(table, 'q')
        if type(detail) is not bool:
            raise ValueError("request detail must be boolean")
        if not detail:
            columns = ",".join("q." + name for name in self.entity_columns[table]
                               if name not in {"metadata_json", "measurements_json"})
            select = select.replace("q.*", columns)
        if sampled_only or (scope == 'attempt' and (from_ms is not None or to_ms is not None)):
            joins += ' JOIN request_facts f ON f.id=q.fact_id'
        turn = 'q'
        if scope == 'attempt':
            joins += ' LEFT JOIN turns u ON u.id=q.turn_key'
            turn = 'u'
        identity = (f",t.ordinal AS trial_ordinal,s.ordinal AS session_ordinal,{turn}.ordinal AS turn_ordinal"
                    + "," + ",".join(
                        f"json_extract({turn}.metadata_json,'$.{key}') AS {key}"
                        for key in ("source_order", "source_session_id", "source_turn_id", "source_branch_id")))
        conditions, params = ["t.run_id=?"], [run_id]
        if type(sampled_only) is not bool:
            raise ValueError("sampled_only must be boolean")
        if sampled_only:
            conditions.append("json_extract(f.trace_json,'$.sampled')=1")
        for column, value in (("t.trial_id", trial_id), ("k.turn_id", turn_id), ("q.status", status), ("s.session_id", session_id)):
            if value is not None:
                conditions.append(f"{column}=?")
                params.append(value)
        observation = self.measurements(run_id, scope="run", scope_id=run_id).get("observation", {})
        clock = observation.get("clock")
        if scope == "turn":
            start = "q.start_ns"
            end = "q.end_ns"
        else:
            start = "COALESCE(f.admitted_ns,f.started_ns)"
            end = "f.result_ready_ns"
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
        order = "t.ordinal,s.ordinal," + ("q.ordinal,k.turn_id" if scope == "turn" else "k.turn_id,q.attempt")
        from .archive import detail_lease
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            # All request rows belong to the only Run, if the snapshot proves it.
            # Count the actual rows; final Run/Trial counters may still be pending.
            run_ids = tuple(row[0] for row in db.execute("SELECT run_id FROM runs"))
            if run_ids == (run_id,) and trial_id is None and turn_id is None and session_id is None:
                count_source = f"FROM {table} q"
                if sampled_only or (scope == 'attempt' and (from_ms is not None or to_ms is not None)):
                    count_source += ' JOIN request_facts f ON f.id=q.fact_id'
                count_where = ' WHERE ' + ' AND '.join(conditions[1:]) if len(conditions) > 1 else ''
                total = db.execute('SELECT count(*) ' + count_source + count_where, params[1:]).fetchone()[0]
            else:
                total = db.execute("SELECT count(*) " + joins + where, params).fetchone()[0]
            keys = []
            if order_by == "e2e_desc" and offset < total:
                from .ranking import saved_e2e_seconds
                db.create_function("saved_e2e_seconds", 4, saved_e2e_seconds, deterministic=True)
                ranked = (joins + ' JOIN metric_definitions d ON d.id=json_extract(q.metrics_json,\'$[0]\')'
                          ' LEFT JOIN attempts a ON a.id=q.final_attempt_id'
                          ' LEFT JOIN metric_definitions b ON b.id=json_extract(a.metrics_json,\'$[0]\')')
                score = 'saved_e2e_seconds(q.metrics_json,d.payload,a.metrics_json,b.payload)'
                keys = [row[0] for row in db.execute(
                    'SELECT q.id,' + score + ' AS e2e_rank ' + ranked + where +
                    ' AND ' + score + ' IS NOT NULL ORDER BY e2e_rank DESC,' + order + ' LIMIT ? OFFSET ?',
                    [*params, limit, offset])]
            elif offset < total:
                trials = db.execute('SELECT trial_id FROM trials WHERE run_id=?' +
                                    (' AND trial_id=?' if trial_id is not None else ''),
                                    [run_id, *([trial_id] if trial_id is not None else [])]).fetchall()
                key_where, key_params = where, list(params)
                if len(trials) == 1:
                    # A fixed Trial ordinal cannot affect ordering. This lets the
                    # sessions_trial_order index stream each Session's small sort.
                    key_where += ' AND s.trial_id=?'
                    key_params.append(trials[0][0])
                    order = order.removeprefix('t.ordinal,')
                page_size = min(limit, total - offset)
                reverse_offset = total - offset - page_size
                # Near the middle, changing direction saves too little traversal.
                reverse = reverse_offset * 2 < offset
                if reverse:
                    order = ','.join(column + ' DESC' for column in order.split(','))
                skip = reverse_offset if reverse else offset
                key_query = "SELECT q.id " + joins + key_where + " ORDER BY " + order + " LIMIT ? OFFSET ?"
                key_arguments = [*key_params, page_size, skip]
                if (scope == 'turn' and len(trials) == 1 and run_ids == (run_id,)
                        and turn_id is None and session_id is None and status is None
                        and from_ms is None and to_ms is None and not sampled_only
                        and skip >= max(total // 4, 4 * page_size)
                        and db.execute('SELECT count(*) FROM sessions').fetchone()[0] == total):
                    # Actual keys, not planned turn_count, prove one Turn per
                    # Session and unique ordinals in this same read snapshot.
                    sizes = db.execute('''SELECT
                        (SELECT count(*) FROM turn_keys),
                        (SELECT count(DISTINCT session_key) FROM turn_keys),
                        (SELECT count(DISTINCT ordinal) FROM sessions WHERE trial_id=?)''',
                        (trials[0][0],)).fetchone()
                    if all(size == total for size in sizes):
                        direction = ' DESC' if reverse else ''
                        key_query = ('SELECT q.id FROM (SELECT id,ordinal FROM sessions WHERE trial_id=? '
                                     'ORDER BY ordinal' + direction + ' LIMIT ? OFFSET ?) s '
                                     'JOIN turn_keys k ON k.session_key=s.id JOIN turns q ON q.id=k.id '
                                     'ORDER BY ' + order)
                        key_arguments = [trials[0][0], page_size, skip]
                keys = [row[0] for row in db.execute(key_query, key_arguments)]
                if reverse:
                    keys.reverse()
            rows = []
            for start_index in range(0, len(keys), 400):
                batch = keys[start_index:start_index + 400]
                rows.extend(db.execute("SELECT " + select + identity + " " + joins +
                    " WHERE q.id IN (" + ','.join('?' for _ in batch) + ')', batch).fetchall())
            by_key = {row['id']: row for row in rows}
            decoded = decode_entities(db, table, [by_key[key] for key in keys], detail=detail)
            for row in decoded:
                row.pop("run_id", None)
        return {"total": total, "items": tuple(decoded)}

    def trials(self, run_id: str, *, include_diagnostics: bool = False) -> tuple[TrialRecord, ...]:
        diagnostics_column = ", d.value_json AS diagnostics_json" if include_diagnostics else ""
        diagnostics_join = (
            "LEFT JOIN measurements d ON d.run_id=t.run_id AND d.scope='trial' "
            "AND d.scope_id=t.trial_id AND d.name='diagnostics'"
        ) if include_diagnostics else ""
        rows = self._rows(
            f"""
            SELECT t.trial_id,t.name,t.ordinal,t.status,t.error,t.started_at,t.finished_at,
                   t.parameters_json AS parameters,t.metadata_json AS metadata,
                   t.session_count,t.turn_count,
                   f.load_profile_json,f.resource_limits_json,
                   f.comparison_group_id,f.comparison_axis_name,
                   f.comparison_axis_value_json,f.comparison_axis_unit,
                   f.repetition_index,f.expected_repetitions,f.scheduling_json,f.validity_requirements_json,f.validity_json,f.execution_status
                   {diagnostics_column}
            FROM trials t LEFT JOIN trial_facts f USING(trial_id)
            {diagnostics_join}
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
            if include_diagnostics and (diagnostics := row["diagnostics_json"]) is not None:
                output[-1]["diagnostics"] = _json_object(diagnostics)
        return tuple(output)

    def run_ids(self) -> tuple[str, ...]:
        return tuple(row[0] for row in self._rows("SELECT run_id FROM runs ORDER BY rowid"))

    def iter_turn_records(self, run_id):
        yield from self._iter_entities('turns', run_id)

    def iter_attempt_records(self, run_id):
        yield from self._iter_entities('attempts', run_id)

    def iter_turn_metric_samples(self, run_id, trial_id):
        """Read one committed snapshot of Turn metrics and their timing/count fields."""
        from .archive import detail_lease
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            for status, offered, started, completed, events, *saved in db.execute("""
                SELECT u.status, f.offered_ns, f.started_ns, f.response_completed_ns, f.output_event_count,
                       u.metrics_json, d.payload, a.metrics_json, b.payload
                FROM trials t
                JOIN sessions s ON s.trial_id=t.trial_id
                JOIN turn_keys k ON k.session_key=s.id
                JOIN turns u ON u.id=k.id
                JOIN request_facts f ON f.id=u.fact_id
                JOIN metric_definitions d ON d.id=json_extract(u.metrics_json, '$[0]')
                LEFT JOIN attempts a ON a.id=u.final_attempt_id
                LEFT JOIN metric_definitions b ON b.id=json_extract(a.metrics_json, '$[0]')
                WHERE t.run_id=? AND t.trial_id=?
                """, (run_id, trial_id)):
                yield status, offered, started, completed, events, restore_turn_metrics(*saved)

    def _iter_entities(self, table, run_id):
        select, source = entity_select(table)
        order = 't.ordinal,s.ordinal,' + ('r.ordinal,k.turn_id' if table == 'turns' else 'k.turn_id,r.attempt')
        from .archive import detail_lease
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            cursor = db.execute(f'SELECT {select} {source} WHERE t.run_id=? ORDER BY {order}', (run_id,))
            while rows := cursor.fetchmany(500):
                for row in decode_entities(db, table, rows):
                    row.pop('run_id', None)
                    if table == 'attempts':
                        row.pop('trial_id', None)
                    yield row

    def iter_summary_records(self, run_id):
        """Stream only formal summaries; never scan or decode request entities."""
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN')
            for table in RESULT_TABLES:
                if table in (*ENTITY_TABLES, "response_quality"):
                    continue
                select, source = summaries.select(table)
                where = 'r.run_id=?'
                if table == 'trial_facts':
                    select += ',t.run_id,t.status'
                    source += ' JOIN trials t USING(trial_id)'
                    where = 't.run_id=?'
                cursor = db.execute(f'SELECT {select} {source} WHERE {where} ORDER BY r.rowid', (run_id,))
                while rows := cursor.fetchmany(500):
                    for row in rows:
                        yield _result_record(table, row)[0]

    def metric_windows(
        self, run_id: str, *, scope: str, scope_id: str
    ) -> tuple[MetricWindowRecord, ...]:
        return tuple(
            map(
                lambda row: MetricWindowRecord(**dict(row)),
                self._rows(
                    """
            SELECT "window",start_ns,end_ns,duration_s,availability,unavailable_reason
            FROM metric_windows WHERE run_id=? AND scope=? AND scope_id=?
            ORDER BY CASE "window" WHEN 'overall' THEN 0 WHEN 'last30s' THEN 1
              WHEN 'drop_first_20pct' THEN 2 WHEN 'steady_occupancy' THEN 3
              WHEN 'steady_strip_10pct' THEN 4 ELSE 5 END, "window"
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
        where = 'run_id=? AND scope=? AND scope_id=? AND "window"=?'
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
        return tuple(cast(GroupedMetricRecord, _result_record("grouped_metrics", row)[0]) for row in self._rows(
            "SELECT * FROM grouped_metrics WHERE run_id=? AND trial_id=? "
            'ORDER BY "window",dimensions_json,metric', (run_id, trial_id),
        ))

    def quality_request_join(self, run_id: str) -> tuple[dict[str, Any], ...]:
        """Join one request's quality score to its stored perf row.

        The SQL key is request_id. ttft, tpot and e2e are copied from the Turn's
        already stored formal metrics. This method does not derive them from clocks.
        Only matched Turns are decoded, under one detail lease and read transaction.
        """
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("run_id is required")
        from .archive import detail_lease
        with detail_lease(self.path), closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            rows = []
            for saved in db.execute(QUALITY_REQUEST_JOIN, (run_id,)):
                row = dict(saved)
                turn = orjson.loads(row.pop("_turn_metrics"))
                layout = orjson.loads(row.pop("_turn_layout"))
                attempt = row.pop("_attempt_metrics")
                base_layout = row.pop("_attempt_layout")
                base = orjson.loads(attempt) if attempt is not None else None
                metrics = restore_metrics(
                    layout, turn[1], removed=turn[2],
                    base_layout=orjson.loads(base_layout) if base is not None else (),
                    base_values=base[1] if base is not None else (),
                )
                for name in ("ttft", "tpot", "e2e"):
                    metric = metrics.get(name) or {}
                    statistics = metric.get("statistics") or {}
                    row[name] = statistics.get("value")
                    row[name + "_unit"] = metric.get("unit")
                rows.append(row)
        return tuple(rows)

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
    def __init__(self, path: Path, run: RunRecord, *, body_store_enabled: bool) -> None:
        self.path, self.run = path, run
        self.body_store_enabled = body_store_enabled
        self.connection: sqlite3.Connection | None = None
        self.finalized = False
        self.writer_lease = None

    @property
    def artifact(self) -> SaverArtifact:
        return SaverArtifact("database", str(self.path))

    def open(self) -> None:
        from .archive import archive_path, register_writer
        if archive_path(self.path).exists():
            raise ValueError("cannot write a frozen result archive")
        self.writer_lease = register_writer(self.path)
        self.connection = ResultDatabase(self.path).connect()
        if self.connection.execute("SELECT count(*) FROM runs").fetchone()[0]:
            raise ValueError("result file already contains a Run")
        if self.body_store_enabled:
            from .schema import INSPECTION_SCHEMA, has_inspection_schema
            if not has_inspection_schema(self.connection):
                self.connection.executescript(INSPECTION_SCHEMA)
        revision = self.connection.execute(
            "UPDATE result_state SET revision=revision+1 WHERE id=1 RETURNING revision"
        ).fetchone()[0]
        self.connection.execute(
            "INSERT INTO runs(run_id,name,status,created_at,preparing_at,started_at,finished_at,error,counts_json,revision) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*_encode_row(_run_row(self.run)), revision),
        )
        self.connection.commit()
        self.entities = EntityStore(self.connection)
        self.statements = {}
        for kind, table in (
            ("sweep", "sweeps"),
            ("trial", "trials"),
            ("trial_fact", "trial_facts"),
            ("measurement", "measurements"),
            ("window", "metric_windows"),
            ("point", "metric_points"),
            ("group", "grouped_metrics"),
            ("response_quality", "response_quality"),
        ):
            columns = [c for c in self.connection.execute(f"PRAGMA table_info({table})") if c[1] != "revision"]
            placeholders = ",".join("?" for _ in columns)
            primary = ",".join(column[1] for column in columns if column[5])
            updates = ",".join(
                f"{column[1]}=excluded.{column[1]}" for column in columns if not column[5]
            )
            # REPLACE deletes parent rows and scans their already-persisted children.
            self.statements[kind] = (
                f"INSERT INTO {table}({','.join(c[1] for c in columns)},revision) VALUES ",
                f"({placeholders},?)",
                f" ON CONFLICT({primary}) DO UPDATE SET {updates},revision=excluded.revision WHERE " + " OR ".join(
                    f"{table}.{c[1]} IS NOT excluded.{c[1]}" for c in columns if not c[5]),
            )

    def write_batch(self, records: Sequence[ResultRecord]) -> ResultCommit | None:
        rows: dict[str, list[tuple]] = defaultdict(list)
        entities = []
        prepared: list[ResultRecord] = []
        quality_rows = None
        for item in records:
            if isinstance(item, MeasurementRecord) and item.name == "evidence":
                stored, samples = detach_quality_samples(item.value)
                if samples is not None:
                    if item.run_id != self.run.id or item.scope != "run" or item.scope_id != self.run.id:
                        raise ValueError("quality samples belong to the Run evidence measurement")
                    quality_rows = samples
                    item = replace(item, value=stored)
            prepared.append(item)
        for item in prepared:
            if isinstance(item, (SessionResultRecord, TurnResultRecord, AttemptResultRecord)):
                entities.append(item)
            elif isinstance(item, MeasurementRecord):
                key = _encode_row((item.run_id, item.scope, item.scope_id, item.name))
                rows["measurement"].append((*key, _json_text(item.value)))
            elif not isinstance(item, (MetricPoint, GroupedMetricRecord)):
                kind, payload = _database_row(self.run.id, item)
                rows[kind].append(_encode_row(payload))
        assert self.connection is not None
        try:
            with self.connection:
                before = self.connection.total_changes
                revision = self.connection.execute("UPDATE result_state SET revision=revision+1 WHERE id=1 RETURNING revision").fetchone()[0]
                self.entities.revision = revision
                for kind, values in summaries.rows(prepared, self.run.id, self.entities.definitions).items():
                    rows[kind].extend(_encode_row(value) for value in values)
                for kind, (prefix, placeholders, suffix) in self.statements.items():
                    if rows[kind]:
                        statement = prefix + ",".join([placeholders] * len(rows[kind])) + suffix
                        self.connection.execute(statement, tuple(chain.from_iterable((*row,revision) for row in rows[kind])))
                self.entities.write(entities)
                if self.body_store_enabled:
                    from .inspections import write_skips
                    write_skips(self.connection, self.run.id, entities)
                if quality_rows is not None:
                    self.connection.execute("DELETE FROM quality_samples WHERE run_id=?", (self.run.id,))
                    self.connection.executemany(
                        "INSERT INTO quality_samples(run_id,request_id,sample_id,metric,score) VALUES (?,?,?,?,?)",
                        [(self.run.id, *row) for row in quality_rows],
                    )
                if self.connection.total_changes == before + 1:
                    self.connection.execute("UPDATE result_state SET revision=revision-1 WHERE id=1")
                    return None
            return ResultCommit(revision)
        except BaseException:
            self.entities.clear()
            raise

    def commit_inspections(self, run_id, rows):
        from .inspections import InspectionStore
        if run_id != self.run.id or self.finalized:
            raise ValueError("inspection requires an active matching Run")
        if not hasattr(self, "inspections"):
            self.inspections = InspectionStore(self.connection)
        return self.inspections.commit(run_id, rows)

    def finalize(self, run: RunRecord) -> SQLiteResultReader:
        assert self.connection is not None
        before = self.connection.total_changes
        with self.connection:
            revision = self.connection.execute("UPDATE result_state SET revision=revision+1 WHERE id=1 RETURNING revision").fetchone()[0]
            if self.body_store_enabled and not self.finalized and self.connection.execute(
                    "SELECT 1 FROM measurements WHERE run_id=? AND name='response_inspector'", (run.id,)).fetchone():
                self.connection.execute("""INSERT INTO inspection_counts(run_id,trial_id,status,n)
                    SELECT t.run_id,t.trial_id,'recorded_attempts',count(a.id) FROM trials t
                    LEFT JOIN sessions s ON t.trial_id=s.trial_id LEFT JOIN turn_keys k ON s.id=k.session_key
                    LEFT JOIN attempts a ON k.id=a.turn_key WHERE t.run_id=? GROUP BY t.trial_id""", (run.id,))
                unresolved = (self.connection.execute("SELECT count(*) FROM temp.inspection_unresolved").fetchone()[0]
                              if hasattr(self, "inspections") else 0)
                self.connection.execute("""UPDATE measurements SET value_json=json_set(value_json,'$.unresolved_attempt_ids',?),
                    revision=? WHERE run_id=? AND scope='run' AND name='response_inspector_state'""",
                    (unresolved, revision, run.id))
            values = _encode_row(_run_row(run))
            names = 'name,status,created_at,preparing_at,started_at,finished_at,error,counts_json'.split(',')
            self.connection.execute("UPDATE runs SET " + ','.join(name+'=?' for name in names) + ",revision=?" +
                " WHERE run_id=? AND (" + ' OR '.join(name+' IS NOT ?' for name in names) + ')',
                (*values[1:], revision, values[0], *values[1:]))
            if self.connection.total_changes == before + 1:
                self.connection.execute("UPDATE result_state SET revision=revision-1 WHERE id=1")
        self.run, self.finalized = run, True
        return SQLiteResultReader(self.path)

    def close(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None
        if self.writer_lease is not None:
            from .archive import finish_writer
            lease, self.writer_lease = self.writer_lease, None
            finish_writer(lease, self.path, finalized=self.finalized and self.run.status in {"succeeded", "failed", "cancelled"})


def parse_settings(settings: dict) -> dict:
    unknown = set(settings) - {"path", "body_store"}
    if unknown:
        raise ValueError(f"unknown sqlite saver setting: {sorted(unknown)[0]}")
    value = settings.get("path")
    if not isinstance(value, str) or not value:
        raise ValueError("saver path is required")
    parsed: dict[str, Any] = {"path": value}
    if "body_store" in settings:
        from .body_store import parse_body_settings
        parsed["body_store"] = parse_body_settings(settings["body_store"])
    return parsed


@register_plugin(
    stage="saver",
    name="sqlite",
    description="Persist windowed Trial and comparison metrics",
    settings_parser=parse_settings,
)
class SQLiteSaver:
    @staticmethod
    def open_reader(location: str):
        from .archive import archive_path
        from .parquet_reader import ArchiveReader
        path = Path(location).resolve()
        if path.is_dir():
            return ArchiveReader(path)
        directory = archive_path(path)
        return ArchiveReader(directory) if directory.exists() else SQLiteResultReader(path)

    def __init__(self, settings) -> None:
        self.path = str(settings["path"])
        self.body_store = settings.get("body_store")
        self.body_store_enabled = bool(self.body_store and self.body_store["enabled"])

    async def open_body_store(self, run_id, base_dir):
        from .body_store import BodyStoreHandle
        if not self.body_store_enabled:
            raise ValueError("sqlite body_store is disabled")
        parent = (Path(base_dir) / Path(self.path).expanduser()).parent
        directory = parent if parent.name == run_id else parent / run_id
        return await BodyStoreHandle.start(run_id, directory / "response-bodies", self.body_store)

    def create_backend(self, run: RunRecord, ctx: SaverContext) -> SaverBackend:
        path = Path(self.path).expanduser()
        if not path.is_absolute():
            path = ctx.base_dir / path
        return _SQLiteBackend(path, run, body_store_enabled=self.body_store_enabled)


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


QUALITY_REQUEST_JOIN = """
SELECT k.turn_id AS turn_id,
       s.session_id AS session_id,
       t.trial_id AS trial_id,
       q.request_id AS request_id,
       q.sample_id AS sample_id,
       q.metric AS metric,
       q.score AS score,
       u.status AS turn_status,
       json_extract(u.metadata_json, '$.source_turn_id') AS source_turn_id,
       f.started_ns AS started_ns,
       f.first_output_ns AS first_output_ns,
       f.response_completed_ns AS response_completed_ns,
       u.metrics_json AS _turn_metrics,
       d.payload AS _turn_layout,
       a.metrics_json AS _attempt_metrics,
       b.payload AS _attempt_layout
FROM quality_samples q
JOIN trials t ON t.run_id = q.run_id
JOIN sessions s ON s.trial_id = t.trial_id
JOIN turn_keys k ON k.session_key = s.id
JOIN turns u ON u.id = k.id
 AND json_extract(u.metadata_json, '$.request_id') = q.request_id
LEFT JOIN request_facts f ON f.id = u.fact_id
LEFT JOIN metric_definitions d ON d.id = json_extract(u.metrics_json, '$[0]')
LEFT JOIN attempts a ON a.id = u.final_attempt_id
LEFT JOIN metric_definitions b ON b.id = json_extract(a.metrics_json, '$[0]')
WHERE q.run_id = ?
ORDER BY q.request_id, q.metric, t.ordinal, s.ordinal, u.ordinal, k.turn_id
"""


def detach_quality_samples(value):
    """Copy per-sample scores out of Run evidence before that JSON is stored."""
    if not isinstance(value, Mapping):
        return value, None
    quality = value.get("quality")
    if not isinstance(quality, Mapping) or "samples" not in quality:
        return value, None
    samples = quality["samples"]
    if isinstance(samples, (str, bytes)) or not isinstance(samples, Sequence):
        raise TypeError("quality samples must be a list")
    rows = []
    seen = set()
    allowed = {"request_id", "sample_id", "metric", "score"}
    for item in samples:
        if not isinstance(item, Mapping):
            raise TypeError("quality sample must be an object")
        unknown = set(item) - allowed
        if unknown:
            raise ValueError("unknown quality sample field: " + ", ".join(sorted(unknown)))
        request_id, sample_id, metric, score = (item.get(name) for name in ("request_id", "sample_id", "metric", "score"))
        if not isinstance(request_id, str) or not request_id or len(request_id) > 4096:
            raise ValueError("quality sample request_id must be non-empty text")
        if not isinstance(sample_id, str) or not sample_id or len(sample_id) > 4096:
            raise ValueError("quality sample sample_id must be non-empty text")
        if not isinstance(metric, str) or not metric or len(metric) > 4096:
            raise ValueError("quality sample metric must be non-empty text")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError("quality sample score must be a finite number")
        key = (request_id, metric)
        if key in seen:
            raise ValueError(f"duplicate quality sample {request_id} metric {metric}")
        seen.add(key)
        rows.append((request_id, sample_id, metric, float(score)))
    stored_quality = {key: item for key, item in quality.items() if key != "samples"}
    stored_quality["sample_count"] = len(rows)
    stored = {key: stored_quality if key == "quality" else item for key, item in value.items()}
    return stored, tuple(rows)


def _database_row(run_id: str, item: ResultRecord) -> tuple[str, tuple]:
    if isinstance(item, ResponseQualityFact):
        if item.identity.run_id != run_id:
            raise ValueError("quality fact belongs to another Run")
        return "response_quality", response_quality.encode(item)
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
    if isinstance(item, MetricWindowResultRecord):
        return "window", tuple(getattr(item, name) for name in _field_names(type(item)))
    raise TypeError(f"unsupported Saver record: {type(item).__name__}")


def _encode_row(row: tuple) -> tuple:
    return tuple(_json_dump(value) if _validate_value(value) else value for value in row)


def _decoded_row(row):
    return {
        key[:-5] if key.endswith("_json") else key:
        orjson.loads(row[key]) if key.endswith("_json") and row[key] is not None else row[key]
        for key in row.keys() if key != "revision"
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
