"""Read schema19 committed current results, without replaying notification history.

Usage: uv run python examples/read-result-updates.py /absolute/path/results.db
The cursor is transient; restart from zero to rebuild current state. Revisions
count commits, not completed requests. No metrics are recalculated here.
"""
import argparse
from collections import Counter
from pathlib import Path

from perf_benchmark.plugins.saver.sqlite import SQLiteResultReader

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('database', type=Path)
args = parser.parse_args()
reader = SQLiteResultReader(args.database)
cursor = None
while True:
    page = reader.read_updates(cursor, limit=500)
    print({'records': dict(Counter(type(update.record).__name__ for update in page.updates)),
           'commit_revision': page.commit_revision, 'caught_up': page.caught_up})
    cursor = page.cursor
    if page.caught_up:
        break
run_id = reader.run_ids()[0]
rows = reader.request_page(run_id, detail=False, limit=10)
print({'total_committed_turns': rows['total'],
       'turns': [row['turn_id'] for row in rows['items']]})
if rows['items']:
    detail = reader.request_page(run_id, turn_id=rows['items'][0]['turn_id'], limit=1)
    print({'detail_fields': tuple(detail['items'][0]), 'output_events': 'external diagnostics only'})
