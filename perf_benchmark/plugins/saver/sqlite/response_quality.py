"""SQLite projections of independent answer-quality facts."""
from dataclasses import asdict, fields

import orjson

from perf_benchmark.pipeline.contracts.response_quality import (
    QUALITY_STATUSES, QualityIdentity, QualitySummary, ResponseQualityFact,
)


def encode(fact):
    identity = fact.identity
    return (identity.run_id, identity.trial_id, identity.session_id, identity.turn_id,
            identity.attempt_no, fact.checker_id, fact.checker_version, fact.config_fingerprint,
            fact.status, int(fact.complete), fact.input_chars, fact.checked_chars,
            orjson.dumps(fact.reason_codes).decode(), fact.started_ns, fact.finished_ns,
            fact.judge_model, fact.score)


def decode(values):
    identity = QualityIdentity(*(values[name] for name in (
        "run_id", "trial_id", "session_id", "turn_id", "attempt_no")))
    return ResponseQualityFact(identity, **{field.name: (
        bool(values[field.name]) if field.name == "complete" else values[field.name])
        for field in fields(ResponseQualityFact) if field.name != "identity"})


ATTEMPTS = ("attempts a JOIN turn_keys k ON k.id=a.turn_key "
            "JOIN sessions s ON s.id=k.session_key JOIN trials t ON t.trial_id=s.trial_id")
IDENTITY_MATCH = ("q.turn_id=k.turn_id AND q.attempt_no=a.attempt AND "
                  "q.session_id=s.session_id AND q.trial_id=s.trial_id AND q.run_id=t.run_id")


def page(db, run_id, *, trial_id=None, turn_id=None, attempt_no=None,
         checker_id=None, status=None, offset=0, limit=50):
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 5000:
        raise ValueError("invalid quality page")
    if checker_id is not None and checker_id not in {"rules", "judge"}:
        raise ValueError("unknown quality checker")
    if status is not None and status not in QUALITY_STATUSES:
        raise ValueError("invalid quality status")
    if attempt_no is not None and (type(attempt_no) is not int or attempt_no < 1):
        raise ValueError("invalid quality attempt_no")
    where, params = ["q.run_id=?"], [run_id]
    for name, value in (("trial_id", trial_id), ("turn_id", turn_id), ("attempt_no", attempt_no),
                        ("checker_id", checker_id), ("status", status)):
        if value is not None:
            where.append("q." + name + "=?")
            params.append(value)
    condition = " AND ".join(where)
    total = db.execute(f"SELECT count(*) FROM response_quality q WHERE {condition}", params).fetchone()[0]
    query = (f"SELECT q.*,EXISTS(SELECT 1 FROM {ATTEMPTS} WHERE {IDENTITY_MATCH}) AS matched "
             f"FROM response_quality q WHERE {condition} "
             "ORDER BY q.turn_id,q.attempt_no,q.checker_id LIMIT ? OFFSET ?")
    output = []
    for row in db.execute(query, [*params, limit, offset]):
        values = dict(row)
        values.pop("revision", None)
        values["reason_codes"] = orjson.loads(values.pop("reason_codes_json"))
        values["complete"], values["matched"] = bool(values["complete"]), bool(values["matched"])
        output.append(values)
    return {"items": tuple(output), "total": total}


def summary(db, run_id, *, trial_id=None):
    """One read transaction; failed capture never disappears from expected_count."""
    row = db.execute("SELECT value_json FROM measurements WHERE run_id=? AND scope='run' "
                     "AND scope_id=? AND name='response_quality'", (run_id, run_id)).fetchone()
    config = orjson.loads(row[0]) if row else {}
    if not config.get("enabled"):
        return ()
    filters, params = "t.run_id=?", [run_id]
    quality_filter, quality_params = "q.run_id=?", [run_id]
    if trial_id is not None:
        filters += " AND s.trial_id=?"
        params.append(trial_id)
        quality_filter += " AND q.trial_id=?"
        quality_params.append(trial_id)
    expected = db.execute(f"SELECT count(*) FROM {ATTEMPTS} WHERE {filters}", params).fetchone()[0]
    result = []
    for checker in config.get("checkers", ()):
        identity = [checker["checker_id"], checker["checker_version"], checker["config_fingerprint"]]
        matched = (f"SELECT q.* FROM {ATTEMPTS} JOIN response_quality q ON {IDENTITY_MATCH} "
                   f"WHERE {quality_filter} AND q.checker_id=? AND q.checker_version=? AND q.config_fingerprint=?")
        arguments = [*quality_params, *identity]
        expressions = ["count(*)", "coalesce(sum(complete),0)"] + [
            f"coalesce(sum(status='{status}'),0)" for status in QUALITY_STATUSES]
        expressions += ["coalesce(sum(input_chars),0)", "coalesce(sum(checked_chars),0)",
                        "coalesce(sum(finished_ns-started_ns),0)"]
        counts = db.execute(f"SELECT {','.join(expressions)} FROM ({matched})", arguments).fetchone()
        all_count = db.execute(f"SELECT count(*) FROM response_quality q WHERE {quality_filter} "
                               "AND q.checker_id=?", [*quality_params, identity[0]]).fetchone()[0]
        reasons = tuple(tuple(r) for r in db.execute(
            f"SELECT j.value,count(*) FROM ({matched}) q,json_each(q.reason_codes_json) j "
            "GROUP BY j.value ORDER BY j.value", arguments))
        result.append(QualitySummary(
            *identity, expected, *counts[:7], expected - counts[0], all_count - counts[0],
            *counts[7:], reasons, checker.get("judge_model")))
    return tuple(result)


def summary_rows(db, run_id):
    """Only bounded Run/Trial/checker aggregates belong to the permanent tier."""
    for trial_id in [None, *(row[0] for row in db.execute(
            "SELECT trial_id FROM trials WHERE run_id=? ORDER BY ordinal", (run_id,)))]:
        for value in summary(db, run_id, trial_id=trial_id):
            row = asdict(value)
            row["reason_counts_json"] = orjson.dumps(row.pop("reason_counts")).decode()
            yield {"run_id": run_id, "trial_id": trial_id, **row}
