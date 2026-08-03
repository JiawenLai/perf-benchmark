from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path


def discover_comparison_plan(
    database: str | Path,
    output: str | Path,
    report_dir: str | Path,
    focus_backend: str,
    baseline_backend: str,
) -> int:
    source, destination = Path(database), Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    query = """
        WITH candidates AS (
          SELECT run_id, started_at,
            json_extract(manifest_json, '$.metadata.engine') AS backend,
            json_extract(effective_config_json, '$.target.model') AS model,
            json_extract(manifest_json, '$.metadata.gpu') AS gpu,
            COALESCE(json_extract(effective_config_json, '$.dataset.reader.kind'),
                     json_extract(effective_config_json, '$.dataset.format')) AS reader,
            COALESCE(json_extract(effective_config_json, '$.dataset.adapter.kind'),
                     json_extract(effective_config_json, '$.dataset.adapter')) AS adapter,
            ROW_NUMBER() OVER (PARTITION BY
              json_extract(manifest_json, '$.metadata.engine'),
              json_extract(effective_config_json, '$.target.model'),
              json_extract(manifest_json, '$.metadata.gpu'),
              COALESCE(json_extract(effective_config_json, '$.dataset.reader.kind'),
                       json_extract(effective_config_json, '$.dataset.format')),
              COALESCE(json_extract(effective_config_json, '$.dataset.adapter.kind'),
                       json_extract(effective_config_json, '$.dataset.adapter'))
              ORDER BY started_at DESC, run_id DESC) AS rank
          FROM runs WHERE status='completed'
        )
        SELECT f.run_id, b.run_id, f.model, f.gpu, f.reader, f.adapter
        FROM candidates f JOIN candidates b
          ON f.model IS b.model AND f.gpu IS b.gpu
         AND f.reader IS b.reader AND f.adapter IS b.adapter
        WHERE f.backend=? AND b.backend=? AND f.rank=1 AND b.rank=1
        ORDER BY f.model, f.gpu, f.reader, f.adapter
    """
    count = 0
    try:
        with sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True) as connection, temporary.open(
            "w", encoding="utf-8"
        ) as stream:
            stream.write('{"jobs":[')
            for focus, baseline, model, gpu, reader, adapter in connection.execute(
                query, (focus_backend, baseline_backend)
            ):
                stream.write(
                    ("," if count else "")
                    + json.dumps(
                        {
                            "command": "export",
                            "argv": [
                                "--db", str(source), "--run-ids", f"{focus},{baseline}",
                                "--focus-run-id", focus, "--format", "html",
                                "--output",
                                str(
                                    Path(report_dir)
                                    / (
                                        (
                                            re.sub(
                                                r"[^A-Za-z0-9._-]+",
                                                "_",
                                                "_".join(
                                                    map(str, (model, gpu, reader, adapter))
                                                ),
                                            ).strip("_")
                                            or "comparison"
                                        )
                                        + ".html"
                                    )
                                ),
                            ],
                        },
                        ensure_ascii=False,
                    )
                )
                count += 1
            stream.write("]}")
        temporary.replace(destination)
        return count
    finally:
        temporary.unlink(missing_ok=True)
