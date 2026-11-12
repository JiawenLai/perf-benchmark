"""Disposable ordered occupancy store, owned by the Metrics writer thread.

DuckDB ART indexes cannot seek an ordered predecessor. SQLite's composite B-tree
keeps that lookup and window traversal independent of unrelated earlier events.
Only selected rows are copied to DuckDB for its exact HUGEINT time weighting.
This is aggregation scratch space, never a formal result database.
"""

from pathlib import Path
import sqlite3

import pyarrow as pa

from .storage import _arrow_table


_SCHEMA = pa.schema([("at_ns", pa.int64()), ("value", pa.int64()), ("sequence", pa.int64())])
_PRIOR = (
    "SELECT at_ns,value,sequence FROM occupancy "
    "WHERE trial_id=? AND kind=? AND at_ns<? ORDER BY at_ns DESC,sequence DESC LIMIT 1"
)
_RANGE = (
    "SELECT at_ns,value,sequence FROM occupancy "
    "WHERE trial_id=? AND kind=? AND at_ns>=? AND at_ns<? ORDER BY at_ns,sequence"
)


class OccupancyStore:
    def __init__(self, directory):
        self.db = sqlite3.connect(str(Path(directory) / "occupancy.sqlite"))
        self.sequence = 0
        try:
            self.db.executescript("""
                PRAGMA cache_size=-2048;
                PRAGMA mmap_size=0;
                PRAGMA temp_store=FILE;
                PRAGMA synchronous=OFF;
                CREATE TABLE occupancy(
                    trial_id TEXT, kind TEXT, at_ns INTEGER, sequence INTEGER, value INTEGER,
                    PRIMARY KEY(trial_id,kind,at_ns,sequence)
                ) WITHOUT ROWID;
            """)
        except BaseException:
            self.db.close()
            raise

    def append(self, rows):
        with self.db:
            self.db.executemany(
                "INSERT INTO occupancy VALUES(?,?,?,?,?)",
                ((trial, kind, at, self.sequence + i, value)
                 for i, (trial, kind, at, value) in enumerate(rows)),
            )
        self.sequence += len(rows)

    def next_at(self, trial, kind, at_ns):
        row = self.db.execute(
            "SELECT at_ns FROM occupancy WHERE trial_id=? AND kind=? AND at_ns>? "
            "ORDER BY at_ns LIMIT 1", (trial, kind, at_ns),
        ).fetchone()
        return row[0] if row is not None else None

    def batches(self, trial, kind, start=None, end=None):
        """At most 4096 rows per Python batch, in stable event-time order."""
        if start is None:
            cursor = self.db.execute(
                "SELECT at_ns,value,sequence FROM occupancy "
                "WHERE trial_id=? AND kind=? ORDER BY at_ns,sequence", (trial, kind),
            )
        else:
            prior = self.db.execute(_PRIOR, (trial, kind, start)).fetchone()
            if prior is not None:
                yield [prior]
            cursor = self.db.execute(_RANGE, (trial, kind, start, end))
        try:
            while rows := cursor.fetchmany(4096):
                yield rows
        finally:
            cursor.close()

    def time_weighted(self, db, trial, kind, start, end):
        db.execute("CREATE TEMP TABLE occupancy_window(at_ns BIGINT,value BIGINT,sequence BIGINT)")
        try:
            for rows in self.batches(trial, kind, start, end):
                db.register("occupancy_batch", _arrow_table(rows, _SCHEMA))
                try:
                    db.execute("INSERT INTO occupancy_window SELECT * FROM occupancy_batch")
                finally:
                    db.unregister("occupancy_batch")
            return db.execute("""
                WITH segments AS (
                    SELECT at_ns,value,
                        lead(at_ns, 1, ?) OVER (ORDER BY at_ns,sequence) AS next_ns
                    FROM occupancy_window
                )
                SELECT coalesce(sum(value::HUGEINT * greatest(
                    0, least(next_ns, ?)-greatest(at_ns, ?)
                )), 0) / greatest(1, ?-?) FROM segments
            """, [end, end, start, end, start]).fetchone()[0]
        finally:
            db.execute("DROP TABLE occupancy_window")

    def release(self, trial):
        with self.db:
            self.db.execute("DELETE FROM occupancy WHERE trial_id=?", (trial,))

    def close(self):
        self.db.close()
