"""Single-owner durable response spool. All calls run on its database thread."""

import hashlib
import math
import os
from pathlib import Path
import secrets
import sqlite3
import time

import orjson


_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples(
 id TEXT PRIMARY KEY, identity TEXT UNIQUE NOT NULL, traceparent TEXT,
 run_id TEXT NOT NULL, source_request_id TEXT NOT NULL,
 trial_id TEXT, turn_id TEXT, attempt_no INTEGER, protocol TEXT NOT NULL,
 complete INTEGER NOT NULL, reason TEXT, digest BLOB NOT NULL, body_bytes INTEGER NOT NULL,
 allocated INTEGER NOT NULL, place TEXT NOT NULL, state TEXT NOT NULL, lease TEXT,
 expires REAL NOT NULL DEFAULT 0, verdict BLOB
);
CREATE UNIQUE INDEX IF NOT EXISTS sample_trace ON samples(traceparent) WHERE traceparent IS NOT NULL;
CREATE INDEX IF NOT EXISTS sample_state ON samples(state,expires);
CREATE INDEX IF NOT EXISTS sample_by_state ON samples(state);
CREATE TABLE IF NOT EXISTS occupancy(
 singleton INTEGER PRIMARY KEY, files INTEGER, allocated INTEGER, awaiting INTEGER, review_bytes INTEGER,
 pending INTEGER, peak_pending INTEGER, peak_body_allocated_bytes INTEGER
);
INSERT OR IGNORE INTO occupancy VALUES (1,0,0,0,0,0,0,0);
CREATE TRIGGER IF NOT EXISTS admit_usage AFTER INSERT ON samples BEGIN
 UPDATE occupancy SET files=files+1,allocated=allocated+NEW.allocated,awaiting=awaiting+(NEW.state='ready'),
 pending=pending+(NEW.state='ready'),peak_pending=max(peak_pending,pending+(NEW.state='ready')),
 peak_body_allocated_bytes=max(peak_body_allocated_bytes,allocated+NEW.allocated);
END;
CREATE TRIGGER IF NOT EXISTS update_usage AFTER UPDATE OF place,state ON samples BEGIN
 UPDATE occupancy SET
 files=files+(NEW.place!='deleted')-(OLD.place!='deleted'),
 allocated=allocated+NEW.allocated*(NEW.place!='deleted')-OLD.allocated*(OLD.place!='deleted'),
 awaiting=awaiting+(NEW.state IN ('ready','leased'))-(OLD.state IN ('ready','leased')),
 pending=pending+(NEW.state IN ('ready','leased','staged'))-(OLD.state IN ('ready','leased','staged')),
 review_bytes=review_bytes+NEW.allocated*(NEW.place='review')-OLD.allocated*(OLD.place='review');
END;
CREATE TABLE IF NOT EXISTS counters(name TEXT PRIMARY KEY, count INTEGER NOT NULL);
"""
_COUNTERS = ("duplicate", "conflict", "rejected_capacity", "rejected_index_capacity", "invalid", "unmatched", "missing_body", "io_error", "retired_tombstones",
             "peak_queue_records", "peak_queue_bytes")
_VERDICT_FIELDS = ("status", "has_issue", "confidence", "threshold", "modelid", "config_id",
                   "inspector_version", "inspected_at", "reason", "delete_after_inspection")


def _sync_directory(directory):
    if os.name == "nt":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class StaleLease(ValueError):
    pass


class BodyIndex:
    def __init__(self, directory, run_id, settings):
        self.directory = Path(directory)
        self.run_id = run_id
        self.settings = settings
        self.cursor = 0
        self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        for name in ("bodies", "review"):
            (self.directory / name).mkdir(mode=0o700, exist_ok=True)
        self.db = sqlite3.connect(self.directory / "index.sqlite", timeout=1)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA locking_mode=EXCLUSIVE")
            self.db.execute("PRAGMA journal_mode=DELETE")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA auto_vacuum=INCREMENTAL")
            self.db.executescript(_SCHEMA)
            self.page_size = self.db.execute("PRAGMA page_size").fetchone()[0]
            self.index_budget = max(128 << 10, settings["max_bytes"] // 8)
            self.db.execute(f"PRAGMA max_page_count={self.index_budget // self.page_size}")
            with self.db:
                self.db.executemany("INSERT OR IGNORE INTO counters VALUES (?,0)", ((key,) for key in _COUNTERS))
            self._recover()
        except BaseException:
            self.db.close()
            raise

    def _path(self, ident, place):
        return self.directory / place / (ident + ".txt")

    def _recover(self):
        for place in ("bodies", "review"):
            for path in (self.directory / place).iterdir():
                if path.suffix == ".tmp" or (path.suffix == ".txt" and
                        not self.db.execute("SELECT 1 FROM samples WHERE id=?", (path.stem,)).fetchone()):
                    path.unlink()
        self.reconcile()

    def count(self, key, delta=1):
        with self.db:
            self.db.execute("UPDATE counters SET count=count+? WHERE name=?", (delta, key))

    def record_queue_peaks(self, records, size):
        with self.db:
            self.db.executemany("UPDATE counters SET count=max(count,?) WHERE name=?",
                                ((records, "peak_queue_records"), (size, "peak_queue_bytes")))

    def _capacity(self):
        self.count("rejected_capacity")
        return {"status": "capacity"}

    def _room_for_index(self, awaiting):
        reserve = awaiting * 4096 + 4 * self.page_size
        while True:
            pages = self.db.execute("PRAGMA page_count").fetchone()[0]
            free = self.db.execute("PRAGMA freelist_count").fetchone()[0]
            if (pages - free) * self.page_size + reserve <= self.index_budget:
                return True
            # Remove only committed, physically deleted tombstones. The formal
            # result retains their deterministic identity and digest indefinitely
            # within its details retention window.
            with self.db:
                removed = self.db.execute("""DELETE FROM samples WHERE rowid IN
                    (SELECT rowid FROM samples WHERE state='deleted' ORDER BY rowid LIMIT 128)""").rowcount
                self.db.execute("UPDATE counters SET count=count+? WHERE name='retired_tombstones'", (removed,))
            if not removed:
                return False

    def accept(self, item):
        body = item["text"].encode("utf-8")
        if len(body) > self.settings["max_body_bytes"]:
            return self._capacity()
        linked = all(item[key] is not None for key in ("trial_id", "turn_id", "attempt_no"))
        state = "ready" if linked or item["traceparent"] else "retained"
        key = ([item["trial_id"], item["turn_id"], item["attempt_no"]] if linked else
               ["trace", item["traceparent"]] if item["traceparent"] else ["source", item["source_request_id"]])
        identity = hashlib.sha256(orjson.dumps(key)).hexdigest()
        digest = hashlib.sha256(body).digest()
        existing = self.db.execute("SELECT * FROM samples WHERE identity=? OR traceparent=?", (identity, item["traceparent"])).fetchall()
        if existing:
            prior = existing[0]
            agrees = all(prior[k] == item[k] or prior[k] is None or item[k] is None
                         for k in ("trial_id", "turn_id", "attempt_no", "traceparent"))
            status = ("duplicate" if len(existing) == 1 and agrees and prior["digest"] == digest
                      and prior["complete"] == item["complete"] and prior["reason"] == item["reason"]
                      else "conflict")
            self.count(status)
            return {"status": status, "id": prior["id"]}
        # Reserve the complete index and rollback journal budgets before admitting body bytes.
        # A row also reserves room for its structured verdict until formal acknowledgment.
        files, used, awaiting = self.db.execute("SELECT files,allocated,awaiting FROM occupancy").fetchone()
        block = getattr(os.stat(self.directory), "st_blksize", 4096) or 4096
        allocated = max(block, ((len(body) + block - 1) // block) * block)
        if files >= self.settings["max_files"] or used + allocated + 2 * self.index_budget + 8 * block > self.settings["max_bytes"]:
            return self._capacity()
        if not self._room_for_index(awaiting + (state == "ready")):
            self.count("rejected_index_capacity")
            return self._capacity()

        ident = hashlib.sha256(orjson.dumps([self.run_id, key])).hexdigest()
        path = self._path(ident, "bodies")
        tmp = path.with_suffix(".tmp")
        try:
            with tmp.open("xb") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(path)
            _sync_directory(path.parent)
            with self.db:
                self.db.execute("""INSERT INTO samples
                    (id,identity,run_id,source_request_id,trial_id,turn_id,attempt_no,traceparent,
                     protocol,complete,reason,digest,body_bytes,allocated,place,state)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'bodies',?)""",
                    (ident, identity, *(item[name] for name in ("run_id", "source_request_id", "trial_id", "turn_id",
                     "attempt_no", "traceparent", "protocol", "complete", "reason")), digest, len(body), allocated, state))
                if state == "retained":
                    self.db.execute("UPDATE counters SET count=count+1 WHERE name='unmatched'")
        except BaseException:
            tmp.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        return {"status": "saved", "id": ident}

    def claim(self, seconds):
        if type(seconds) is not int or not 1 <= seconds <= 86400:
            raise ValueError("invalid lease_seconds")
        now = time.time()
        row = self.db.execute("""SELECT * FROM samples WHERE state='leased' AND expires<=?
                                 ORDER BY expires LIMIT 1""", (now,)).fetchone()
        if row is None:
            row = self.db.execute("SELECT * FROM samples WHERE state='ready' ORDER BY rowid LIMIT 1").fetchone()
        if row is None:
            return None
        complete, reason = bool(row["complete"]), row["reason"]
        try:
            text = self._path(row["id"], row["place"]).read_bytes().decode("utf-8")
        except FileNotFoundError:
            text, complete, reason = "", False, "missing_body"
            if row["reason"] != reason:
                self.count("missing_body")
        lease = secrets.token_urlsafe(24)
        with self.db:
            self.db.execute("""UPDATE samples SET state='leased', lease=?, expires=?,complete=?,reason=? WHERE id=?""",
                            (lease, now + seconds, complete, reason, row["id"]))
        return {"id": row["id"], "lease": lease, "text": text, "complete": complete, "reason": reason}

    def stage(self, value):
        if set(value) != {"id", "lease", *_VERDICT_FIELDS}:
            raise ValueError("invalid verdict fields")
        stored = {key: value[key] for key in _VERDICT_FIELDS}
        for key in ("modelid", "config_id", "inspector_version", "inspected_at"):
            if not isinstance(stored[key], str) or not 0 < len(stored[key].encode()) <= 512:
                raise ValueError("invalid verdict identity")
        if stored["reason"] is not None and (not isinstance(stored["reason"], str) or len(stored["reason"]) > 128):
            raise ValueError("invalid verdict reason")
        threshold, confidence = stored["threshold"], stored["confidence"]
        for number in ([threshold] if confidence is None else [threshold, confidence]):
            if type(number) not in (int, float) or not math.isfinite(number) or not 0 <= number <= 1:
                raise ValueError("invalid verdict score")
        status = stored["status"]
        if status in ("pass", "issue", "review"):
            if type(stored["has_issue"]) is not bool or confidence is None:
                raise ValueError("missing verdict classification")
            expected = "review" if confidence <= threshold else "issue" if stored["has_issue"] else "pass"
            if status != expected:
                raise ValueError("incorrect verdict classification")
        elif status not in ("error", "not_applicable", "incomplete") or confidence is not None or stored["has_issue"] is not None:
            raise ValueError("invalid verdict status")
        if type(stored["delete_after_inspection"]) is not bool:
            raise ValueError("invalid delete_after_inspection")
        row = self.db.execute("SELECT * FROM samples WHERE id=?", (value["id"],)).fetchone()
        encoded = orjson.dumps(stored)
        if row is not None and row["lease"] == value["lease"] and row["verdict"] == encoded:
            return
        if row is None or row["state"] != "leased" or row["lease"] != value["lease"] or row["expires"] <= time.time():
            raise StaleLease("stale lease")
        if status in ("pass", "issue", "review") and (not row["complete"] or row["reason"]):
            raise ValueError("uninspectable body")
        with self.db:
            self.db.execute("UPDATE samples SET state='staged',verdict=? WHERE id=?", (encoded, row["id"]))
        if status in ("review", "error"):
            self._move_for_review(row)

    def verdicts(self, limit):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("invalid verdict limit")
        rows = self.db.execute("SELECT rowid AS seq,* FROM samples WHERE state='staged' AND rowid>? ORDER BY rowid LIMIT ?",
                               (self.cursor, limit)).fetchall()
        if not rows and self.cursor:
            self.cursor = 0
            return self.verdicts(limit)
        result = []
        for row in rows:
            self.cursor = row["seq"]
            record = {k: row[k] for k in ("id", "run_id", "trial_id", "turn_id", "attempt_no", "source_request_id",
                                           "traceparent", "protocol", "body_bytes")}
            result.append({**record, "complete": bool(row["complete"]), "source_reason": row["reason"],
                           "body_sha256": bytes(row["digest"]).hex(), **orjson.loads(row["verdict"])})
        return result

    def _move_for_review(self, row):
        ident = row["id"]
        target = self._path(ident, "review")
        if not target.exists():
            used = self.db.execute("SELECT review_bytes FROM occupancy").fetchone()[0]
            if row["allocated"] + used > self.settings["review_max_bytes"]:
                return False
            source = self._path(ident, "bodies")
            source.replace(target)
            _sync_directory(source.parent)
            _sync_directory(target.parent)
        with self.db:
            self.db.execute("UPDATE samples SET place='review' WHERE id=?", (ident,))
        return True

    def acknowledge(self, ids):
        if not isinstance(ids, list) or len(ids) > 1000 or not all(isinstance(v, str) for v in ids):
            raise ValueError("invalid acknowledgment batch")
        with self.db:
            self.db.executemany("UPDATE samples SET state='cleanup' WHERE id=? AND state='staged'", ((v,) for v in ids))
        for ident in ids:
            row = self.db.execute("SELECT * FROM samples WHERE id=? AND state='cleanup'", (ident,)).fetchone()
            if row:
                self._finish(row)

    def _finish(self, row):
        verdict = orjson.loads(row["verdict"])
        if verdict["status"] in ("review", "error"):
            if not self._move_for_review(row):
                return
            state, place = "review", "review"
        elif verdict["status"] in ("pass", "issue") and verdict["delete_after_inspection"]:
            path = self._path(row["id"], "bodies")
            path.unlink(missing_ok=True)
            _sync_directory(path.parent)
            state, place = "deleted", "deleted"
        else:
            state, place = "retained", "bodies"
        with self.db:
            # The formal transaction owns the verdict after acknowledgment. Keep compact
            # identity/digest tombstones until the index needs their pages.
            self.db.execute("""UPDATE samples SET state=?,place=?,lease=NULL,
                            verdict=CASE WHEN ?='deleted' THEN NULL ELSE verdict END WHERE id=?""",
                            (state, place, state, row["id"]))

    def reconcile(self):
        for row in self.db.execute("SELECT * FROM samples WHERE state='cleanup'"):
            self._finish(row)
        for row in self.db.execute("SELECT * FROM samples WHERE state='staged' AND place='bodies'"):
            if orjson.loads(row["verdict"])["status"] in ("review", "error"):
                self._move_for_review(row)

    def pending(self):
        return self.db.execute("SELECT pending FROM occupancy").fetchone()[0]

    def diagnostics(self):
        result = dict(self.db.execute("SELECT name,count FROM counters"))
        counts = dict(self.db.execute("SELECT state,count(*) FROM samples GROUP BY state"))
        result.update({k: counts.get(k, 0) for k in ("review", "retained", "deleted")})
        result["deleted"] += result["retired_tombstones"]
        result.update(self.db.execute("SELECT peak_pending,peak_body_allocated_bytes FROM occupancy").fetchone())
        review_pending = self.db.execute("""SELECT count(*) FROM samples WHERE state IN ('cleanup','staged')
            AND place='bodies' AND json_extract(CAST(verdict AS TEXT),'$.status') IN ('review','error')""").fetchone()[0]
        return {**result, "saved": sum(counts.values()) + result["retired_tombstones"], "pending": self.pending(),
                "review_pending": review_pending, "uncommitted": counts.get("staged", 0),
                "body_bytes": self.db.execute("SELECT coalesce(sum(body_bytes),0) FROM samples WHERE place!='deleted'").fetchone()[0]}

    def close(self):
        self.db.close()
