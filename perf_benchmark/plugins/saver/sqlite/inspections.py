"""Body-free inspector transactions and committed Run/Trial projections."""
from contextlib import closing
from dataclasses import astuple, fields, replace
from pathlib import Path
import sqlite3

import duckdb
import orjson

from perf_benchmark.pipeline.contracts.results import AttemptResultRecord, InspectionVerdict, RecordPage

from .archive import detail_lease


COLUMNS = tuple(field.name for field in fields(InspectionVerdict))
SELECT = ",".join(COLUMNS)
SCORED = {"pass", "issue", "review"}
UNSCORED = {"error", "not_applicable", "incomplete"}
ATTEMPTS = """FROM attempts a JOIN turn_keys k ON k.id=a.turn_key
    JOIN sessions s ON s.id=k.session_key JOIN trials t ON t.trial_id=s.trial_id"""


def _valid(verdict, run_id):
    def fraction(value):
        return type(value) in (float, int) and 0 <= value <= 1
    if (verdict.run_id != run_id or not fraction(verdict.threshold)
            or not all(isinstance(value, str) and 0 < len(value) <= 4096 for value in
                       (verdict.id, verdict.source_request_id, verdict.modelid, verdict.config_id,
                        verdict.inspector_version))):
        return False
    optional_text = (verdict.trial_id, verdict.turn_id, verdict.traceparent, verdict.reason, verdict.inspected_at,
                     verdict.protocol, verdict.source_reason, verdict.body_sha256)
    if any(value is not None and (not isinstance(value, str) or len(value) > 4096) for value in optional_text):
        return False
    if not isinstance(verdict.status, str) or (verdict.complete is not None and type(verdict.complete) is not bool):
        return False
    if verdict.body_bytes is not None and (type(verdict.body_bytes) is not int or not 0 <= verdict.body_bytes < 2**63):
        return False
    if verdict.attempt_no is not None and (type(verdict.attempt_no) is not int or not 1 <= verdict.attempt_no < 2**63):
        return False
    if verdict.status in UNSCORED:
        return verdict.has_issue is None and verdict.confidence is None
    if verdict.status not in SCORED or type(verdict.has_issue) is not bool or not fraction(verdict.confidence):
        return False
    expected = "review" if verdict.confidence <= verdict.threshold else ("issue" if verdict.has_issue else "pass")
    return verdict.status == expected


def write_skips(db, run_id, entities):
    """Record rejected captures in the same transaction as their Attempt, with no extra queue."""
    for attempt in entities:
        if not isinstance(attempt, AttemptResultRecord):
            continue
        reason = attempt.measurements.get("inspection_skip_reason")
        if not reason:
            continue
        source = f"{attempt.turn_id}:{attempt.attempt}"
        row = db.execute("""INSERT INTO inspection_verdicts(
                id,source_request_id,run_id,trial_id,turn_id,attempt_no,status,reason,source_reason,
                complete,threshold,modelid,config_id,inspector_version,protocol)
            SELECT ?,?,?,s.trial_id,?,?,'incomplete',?,?,0,
                json_extract(value_json,'$.confidence'),json_extract(value_json,'$.modelid'),
                json_extract(value_json,'$.config_id'),json_extract(value_json,'$.inspector_version'),
                json_extract(value_json,'$.protocol')
            FROM sessions s JOIN measurements m ON m.run_id=? AND m.scope='run' AND m.scope_id=m.run_id
            WHERE s.session_id=? AND m.name='response_inspector'
            ON CONFLICT(run_id,turn_id,attempt_no) DO NOTHING RETURNING trial_id""",
            ("skip:" + source, source, run_id, attempt.turn_id, attempt.attempt, reason, reason,
             run_id, attempt.session_id)).fetchone()
        if row:
            db.execute("""INSERT INTO inspection_counts VALUES (?,?,'incomplete',1)
                ON CONFLICT(run_id,trial_id,status) DO UPDATE SET n=n+1""", (run_id, row[0]))


class InspectionStore:
    def __init__(self, db):
        self.db = db
        db.execute("CREATE TEMP TABLE inspection_unresolved(sample_id TEXT PRIMARY KEY)")

    def _resolve(self, verdict):
        params = [verdict.run_id]
        where = ["t.run_id=?"]
        source = ATTEMPTS
        if not verdict.traceparent and not all((verdict.trial_id, verdict.turn_id, verdict.attempt_no)):
            return None
        if verdict.turn_id is not None and verdict.attempt_no is not None:
            where += ["k.turn_id=?", "a.attempt=?"]
            params += [verdict.turn_id, verdict.attempt_no]
        if verdict.traceparent is not None:
            source += " JOIN inspection_trace_attempts i ON i.attempt_id=a.id"
            where.append("i.traceparent=?")
            params.append(verdict.traceparent)
        rows = self.db.execute(f"SELECT t.trial_id,k.turn_id,a.attempt {source} WHERE "
                               + " AND ".join(where) + " LIMIT 2", params).fetchall()
        supplied = (verdict.trial_id, verdict.turn_id, verdict.attempt_no)
        if len(rows) != 1 or any(given is not None and actual != given for actual, given in zip(rows[0], supplied)):
            return None
        return replace(verdict, trial_id=rows[0][0], turn_id=rows[0][1], attempt_no=rows[0][2])

    def commit(self, run_id, verdicts):
        ack = []
        with self.db:
            config_row = self.db.execute("""SELECT value_json FROM measurements WHERE run_id=? AND scope='run'
                AND scope_id=? AND name='response_inspector'""", (run_id, run_id)).fetchone()
            config = orjson.loads(config_row[0]) if config_row else {}
            if not config.get("enabled"):
                return []
            changed = False
            for incoming in verdicts:
                supplied = {"modelid": incoming.modelid, "config_id": incoming.config_id,
                            "confidence": incoming.threshold, "inspector_version": incoming.inspector_version}
                if any(name in config and config[name] != value for name, value in supplied.items()):
                    continue
                if not _valid(incoming, run_id):
                    continue
                verdict = self._resolve(incoming)
                if verdict is None:
                    if incoming.traceparent or all((incoming.trial_id, incoming.turn_id, incoming.attempt_no)):
                        self.db.execute("INSERT OR IGNORE INTO inspection_unresolved VALUES(?)", (incoming.id,))
                    continue
                self.db.execute("DELETE FROM inspection_unresolved WHERE sample_id=?", (incoming.id,))
                values = astuple(verdict)
                existing = self.db.execute(f"""SELECT {SELECT} FROM inspection_verdicts
                    WHERE id=? OR (run_id=? AND turn_id=? AND attempt_no=?)""",
                    (verdict.id, run_id, verdict.turn_id, verdict.attempt_no)).fetchall()
                if existing:
                    # A compacted source may be rejudged later. Only accept its
                    # prior receipt for the same content, configuration and disposition.
                    if len(existing) == 1 and verdict.body_sha256:
                        prior = InspectionVerdict(*existing[0])
                        same = replace(verdict, inspected_at=prior.inspected_at, confidence=prior.confidence) == prior
                    else:
                        same = existing == [values]
                    if not same:
                        added = self.db.execute("INSERT OR IGNORE INTO inspection_conflicts VALUES (?,?,?)",
                                                (run_id, verdict.trial_id, verdict.id)).rowcount
                        if added:
                            self._count(run_id, verdict.trial_id, "conflict")
                            changed = True
                        continue
                else:
                    self.db.execute(f"INSERT INTO inspection_verdicts({SELECT}) VALUES("
                                    + ",".join("?" for _ in values) + ")", values)
                    self._count(run_id, verdict.trial_id, verdict.status)
                    changed = True
                ack.append(verdict.id)
            if changed:
                self.db.execute("UPDATE result_state SET revision=revision+1 WHERE id=1")
        return ack

    def _count(self, run_id, trial_id, status):
        self.db.execute("""INSERT INTO inspection_counts VALUES (?,?,?,1)
            ON CONFLICT(run_id,trial_id,status) DO UPDATE SET n=n+1""", (run_id, trial_id, status))


def _require_trial(reader, run_id, trial_id):
    if trial_id is not None and not reader._rows(
            "SELECT 1 FROM trials WHERE run_id=? AND trial_id=?", (run_id, trial_id)):
        raise ValueError("trial_not_in_run")


def summary(reader, run_id, trial_id):
    _require_trial(reader, run_id, trial_id)
    configuration = reader._rows("""SELECT name,value_json FROM measurements WHERE run_id=? AND scope='run'
        AND scope_id=? AND name IN ('response_inspector','response_inspector_state')""", (run_id, run_id))
    settings = {row["name"]: orjson.loads(row["value_json"]) for row in configuration}
    filters, params = (" AND trial_id=?", [run_id, trial_id]) if trial_id else ("", [run_id])
    enabled = settings.get("response_inspector", {}).get("enabled", False)
    counts = {r["status"]: int(r["n"]) for r in reader._rows(
        f"SELECT status,SUM(n) AS n FROM inspection_counts WHERE run_id=?{filters} GROUP BY status", params)} if enabled else {}
    passed, issues = counts.get("pass", 0), counts.get("issue", 0)
    auto = passed + issues
    state = settings.get("response_inspector_state", {})
    worker_state = state.get("status", "running" if enabled else "disabled")
    availability = "disabled"
    if enabled:
        availability = "available" if auto else ("waiting" if worker_state == "running" else "no_auto_decisions")
        if not auto and worker_state not in {"running", "finished"}:
            availability = "unavailable"
    source = state.get("coverage", {}) if trial_id is None else {}
    unmatched_source = source.get("unmatched")
    unresolved = state.get("unresolved_attempt_ids")
    unmatched = unmatched_source + unresolved if trial_id is None and unmatched_source is not None and unresolved is not None else None
    expected = counts.get("recorded_attempts")
    checked = auto + counts.get("review", 0)
    return dict(availability=availability, worker_state=worker_state,
                source_unmatched_count=unmatched_source, unmatched_count=unmatched,
                recorded_attempts=counts.get("recorded_attempts"), issue_count=issues if auto else None, auto_count=auto,
                pass_count=passed, review_count=counts.get("review", 0), error_count=counts.get("error", 0),
                incomplete_count=counts.get("incomplete", 0), not_applicable_count=counts.get("not_applicable", 0),
                conflict_count=counts.get("conflict", 0), matched_count=sum(counts.get(s, 0) for s in SCORED | UNSCORED),
                issue_rate=issues / auto if auto else None, expected_attempts=expected,
                coverage=checked / expected if expected else None,
                source_coverage=source)


def page(reader, run_id, trial_id, offset, limit, *, archive=None) -> RecordPage:
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("inspection pagination requires offset >= 0 and limit in [1, 100]")
    _require_trial(reader, run_id, trial_id)
    where, params = "run_id=?", [run_id]
    if trial_id:
        where += " AND trial_id=?"
        params.append(trial_id)
    def read(rows) -> RecordPage:
        total = rows("SELECT COUNT(*) AS n FROM inspection_verdicts WHERE " + where, params)[0]["n"]
        items = rows(f"SELECT {SELECT} FROM inspection_verdicts WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
                     [*params, limit, offset])
        return {"total": total, "items": tuple(dict(row, has_issue=None if row["has_issue"] is None
                else bool(row["has_issue"]), complete=None if row["complete"] is None else bool(row["complete"]))
                for row in items)}
    source = reader.path if archive is None else archive.parent / reader.info["source_name"]
    with detail_lease(source):
        if not reader._rows("SELECT 1 FROM measurements WHERE run_id=? AND scope='run' AND name='response_inspector'", (run_id,)):
            return {"items": (), "total": 0}
        if archive is None:
            with closing(sqlite3.connect(reader.path.as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN")
                return read(lambda query, parameters: db.execute(query, parameters).fetchall())
        with duckdb.connect(config={"threads": 1}) as db:
            parquet = Path(archive, "details", "inspection_verdicts.parquet")
            if not parquet.is_file():
                raise ValueError("detail_unavailable")
            db.from_parquet(str(parquet), hive_partitioning=False).create_view("inspection_verdicts")
            def rows(query, parameters):
                cursor = db.execute(query, parameters)
                return [dict(zip((col[0] for col in cursor.description), row)) for row in cursor.fetchall()]
            return read(rows)
