"""Single-owner durable response body index. All calls run on its database thread."""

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
 id TEXT PRIMARY KEY,
 run_id TEXT NOT NULL, source_request_id TEXT NOT NULL,
 trial_id TEXT NOT NULL, turn_id TEXT NOT NULL, attempt_no INTEGER NOT NULL, protocol TEXT NOT NULL,
 complete INTEGER NOT NULL, reason TEXT, digest BLOB NOT NULL, body_bytes INTEGER NOT NULL,
 allocated INTEGER NOT NULL, place TEXT NOT NULL, state TEXT NOT NULL, lease TEXT,
 expires REAL NOT NULL DEFAULT 0, verdict BLOB
);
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
_COUNTERS = ("duplicate", "conflict", "rejected_capacity", "rejected_index_capacity", "invalid",
             "unmatched", "missing_body", "io_error", "retired_tombstones")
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
        self._check_paths("bodies", "review", "index.sqlite")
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

    def _check_paths(self, *names):
        if (self.directory.parent.is_symlink() or self.directory.is_symlink()
                or any((self.directory / name).is_symlink() for name in names)):
            raise OSError("response body paths must not be symlinks")

    def _path(self, ident, place):
        relative = Path(place) / (ident + ".txt")
        self._check_paths(place, relative)
        return self.directory / relative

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
        if (not isinstance(item, dict)
                or set(item) != {"trial_id", "turn_id", "attempt_no", "protocol", "text", "complete", "reason"}
                or any(not isinstance(item[k], str) or not item[k] for k in ("trial_id", "turn_id", "protocol"))
                or type(item["attempt_no"]) is not int or not 1 <= item["attempt_no"] < 2**63
                or not isinstance(item["text"], str) or type(item["complete"]) is not bool
                or (item["reason"] is not None and not isinstance(item["reason"], str))):
            raise ValueError("invalid response body")
        body = item["text"].encode("utf-8")
        if len(body) > min(self.settings["max_body_bytes"], self.settings["queue_bytes"]):
            return self._capacity()
        key = [item["trial_id"], item["turn_id"], item["attempt_no"]]
        ident = hashlib.sha256(orjson.dumps([self.run_id, key])).hexdigest()
        digest = hashlib.sha256(body).digest()
        prior = self.db.execute("SELECT * FROM samples WHERE id=?", (ident,)).fetchone()
        if prior:
            agrees = prior["digest"] == digest and all(
                prior[k] == item[k] for k in ("protocol", "complete", "reason"))
            status = "duplicate" if agrees else "conflict"
            self.count(status)
            return {"status": status, "id": ident}
        # Reserve the complete index and rollback journal budgets before admitting body bytes.
        # A row also reserves room for its structured verdict until formal acknowledgment.
        files, used, awaiting = self.db.execute("SELECT files,allocated,awaiting FROM occupancy").fetchone()
        block = getattr(os.stat(self.directory), "st_blksize", 4096) or 4096
        allocated = max(block, ((len(body) + block - 1) // block) * block)
        if files >= self.settings["max_files"] or used + allocated + 2 * self.index_budget + 8 * block > self.settings["max_bytes"]:
            return self._capacity()
        if not self._room_for_index(awaiting + 1):
            self.count("rejected_index_capacity")
            return self._capacity()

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
                    (id,run_id,source_request_id,trial_id,turn_id,attempt_no,
                     protocol,complete,reason,digest,body_bytes,allocated,place,state)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'bodies','ready')""",
                    (ident, self.run_id, f"{item['turn_id']}:{item['attempt_no']}", *key,
                     item["protocol"], item["complete"], item["reason"], digest, len(body), allocated))
        except BaseException:
            tmp.unlink(missing_ok=True)
            path.unlink(missing_ok=True)
            raise
        return {"status": "saved", "id": ident}

    def claim(self, seconds, limit):
        if type(seconds) is not int or not 1 <= seconds <= 86400:
            raise ValueError("invalid lease_seconds")
        if type(limit) is not int or not 1 <= limit <= 128:
            raise ValueError("invalid claim limit")
        now = time.time()
        rows = self.db.execute("""SELECT * FROM samples WHERE state='leased' AND expires<=?
                                  ORDER BY expires LIMIT ?""", (now, limit)).fetchall()
        if len(rows) < limit:
            rows.extend(self.db.execute("SELECT * FROM samples WHERE state='ready' ORDER BY rowid LIMIT ?",
                                        (limit - len(rows),)))
        claims = []
        size = 0
        with self.db:
            for row in rows:
                # A large answer travels alone. Never prefetch beyond free Judge slots.
                if claims and size + row["body_bytes"] > 1 << 20:
                    break
                complete, reason = bool(row["complete"]), row["reason"]
                try:
                    text = self._path(row["id"], row["place"]).read_bytes().decode("utf-8")
                except FileNotFoundError:
                    text, complete, reason = "", False, "missing_body"
                    if row["reason"] != reason:
                        self.db.execute("UPDATE counters SET count=count+1 WHERE name='missing_body'")
                lease = secrets.token_urlsafe(24)
                self.db.execute("""UPDATE samples SET state='leased', lease=?, expires=?,complete=?,reason=? WHERE id=?""",
                                (lease, now + seconds, complete, reason, row["id"]))
                claims.append({"id": row["id"], "lease": lease, "text": text, "complete": complete, "reason": reason})
                size += row["body_bytes"]
        return claims

    def stage(self, items):
        if not isinstance(items, list) or not 1 <= len(items) <= 128:
            raise ValueError("invalid verdict batch")
        review = []
        stale = 0
        with self.db:
            for value in items:
                try:
                    row = self._stage(value)
                except StaleLease:
                    stale += 1
                    continue
                if row is not None:
                    review.append(row)
        for row in review:
            self._move_for_review(row)
        return stale

    def _stage(self, value):
        if not isinstance(value, dict) or set(value) != {"id", "lease", *_VERDICT_FIELDS}:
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
        self.db.execute("UPDATE samples SET state='staged',verdict=? WHERE id=?", (encoded, row["id"]))
        if status in ("review", "error"):
            return row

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
                                           "protocol", "body_bytes")}
            result.append({**record, "traceparent": None, "complete": bool(row["complete"]), "source_reason": row["reason"],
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
        self._finish(self.db.execute("SELECT * FROM samples WHERE id=? AND state='cleanup'", (ident,)).fetchone()
                     for ident in ids)

    def _finish(self, rows):
        # 'cleanup' is already durable. A crash before the second commit can replay
        # every unlink safely, including those completed before a directory sync.
        updates = []
        deleted = False
        for row in rows:
            if row is None:
                continue
            verdict = orjson.loads(row["verdict"])
            if verdict["status"] in ("review", "error"):
                if not self._move_for_review(row):
                    continue
                state, place = "review", "review"
            elif verdict["status"] in ("pass", "issue") and verdict["delete_after_inspection"]:
                self._path(row["id"], "bodies").unlink(missing_ok=True)
                deleted = True
                state, place = "deleted", "deleted"
            else:
                state, place = "retained", "bodies"
            updates.append((state, place, state, row["id"]))
        if deleted:
            _sync_directory(self.directory / "bodies")
        with self.db:
            self.db.executemany("""UPDATE samples SET state=?,place=?,lease=NULL,
                                verdict=CASE WHEN ?='deleted' THEN NULL ELSE verdict END WHERE id=?""", updates)

    def reconcile(self):
        rows = self.db.execute("SELECT * FROM samples WHERE state='cleanup'")
        while batch := rows.fetchmany(100):
            self._finish(batch)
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
