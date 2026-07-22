from __future__ import annotations

import argparse
import asyncio
import json
import re
import sqlite3
import tempfile
from pathlib import Path

from perf_benchmark.application import run_benchmark
from perf_benchmark.config import load_effective_config
from perf_benchmark.config import MySqlSyncConfig
from perf_benchmark.results.export_cli import add_export_arguments, run_export
from perf_benchmark.results.models import ReportSource


def run_plan(args) -> int:
    return asyncio.run(_run_plan(Path(args.file), args.dry_run))


async def _run_plan(path: Path, dry_run: bool) -> int:
    value = json.loads(path.read_text(encoding="utf-8"))
    jobs = value.get("jobs") if isinstance(value, dict) else None
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("run plan must contain a non-empty jobs list")
    export_parser = argparse.ArgumentParser(prog="perf-benchmark export")
    add_export_arguments(export_parser)
    completed = []
    for index, job in enumerate(jobs):
        if not isinstance(job, dict) or job.get("command") not in {"run", "export"}:
            raise ValueError(f"run plan job {index} must be a run or export object")
        if job["command"] == "run":
            config_path = Path(job["config"])
            if not config_path.is_absolute():
                config_path = path.parent / config_path
            config = load_effective_config(config_path, overrides=job.get("set", ()))
            if not dry_run:
                await run_benchmark(config)
        else:
            argv = job.get("argv")
            if not isinstance(argv, list) or not all(isinstance(item, str) for item in argv):
                raise ValueError(f"run plan export job {index} requires string argv")
            export_args = export_parser.parse_args(argv)
            if not dry_run:
                await asyncio.to_thread(run_export, export_args)
        completed.append({"index": index, "command": job["command"]})
    print(json.dumps({"dry_run": dry_run, "jobs": completed}))
    return 0


def discover_comparison_plan(
    output, report_dir, focus_backend: str, baseline_backend: str, driver_loader=None
) -> int:
    config = MySqlSyncConfig()
    driver = driver_loader() if driver_loader else __import__("pymysql")
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(
        prefix=".comparison-", suffix=".db", dir=destination.parent, delete=False
    )
    file.close()
    database = Path(file.name)
    temporary = destination.with_suffix(f"{destination.suffix}.tmp")
    remote = None
    try:
        remote = driver.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password.get_secret_value(),
            database=config.database,
            cursorclass=driver.cursors.DictCursor,
        )
        with sqlite3.connect(database) as local:
            local.execute(
                "CREATE TABLE cases(case_id TEXT,backend TEXT,model TEXT,gpu TEXT,mode TEXT,"
                "dataset_type TEXT,inference_mode TEXT,created TEXT,PRIMARY KEY(backend,model,gpu,"
                "mode,dataset_type,inference_mode))"
            )
            with remote.cursor() as cursor:
                cursor.execute(
                    "SELECT case_id,backend,model,gpu,mode,dataset_type,other_params,created_at "
                    "FROM meta_data WHERE backend IN (%s,%s) AND model IS NOT NULL "
                    "AND model != 'unknown' AND is_deleted=0",
                    (focus_backend, baseline_backend),
                )
                while batch := cursor.fetchmany(1000):
                    for row in batch:
                        try:
                            params = json.loads(row.get("other_params") or "{}")
                        except json.JSONDecodeError:
                            params = {}
                        values = (
                            str(row.get(name) or "")
                            for name in (
                                "case_id",
                                "backend",
                                "model",
                                "gpu",
                                "mode",
                                "dataset_type",
                            )
                        )
                        local.execute(
                            "INSERT INTO cases VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO UPDATE SET "
                            "case_id=excluded.case_id,created=excluded.created "
                            "WHERE excluded.created > cases.created",
                            (
                                *values,
                                str(params.get("inference_mode") or ""),
                                str(row["created_at"]),
                            ),
                        )
            pairs = local.execute(
                "SELECT f.case_id,b.case_id,f.model,f.gpu,f.mode,f.dataset_type,f.inference_mode "
                "FROM cases f JOIN cases b USING(model,gpu,mode,dataset_type) "
                "WHERE f.backend=? AND b.backend=? AND f.inference_mode!='customized' "
                "AND b.inference_mode='customized' ORDER BY f.model,f.gpu,f.mode,f.dataset_type",
                (focus_backend, baseline_backend),
            )
            report_root = Path(report_dir)
            count = 0
            with temporary.open("w", encoding="utf-8") as stream:
                stream.write('{"jobs":[')
                for focus, baseline, model, gpu, mode, dataset, inference in pairs:
                    label = _safe_name("_".join((model, gpu, mode, dataset, inference)))
                    job = {
                        "command": "export",
                        "argv": [
                            "--source",
                            ReportSource.MYSQL.value,
                            "--host",
                            config.host,
                            "--port",
                            str(config.port),
                            "--user",
                            config.user,
                            "--db",
                            config.database,
                            "--cases",
                            focus,
                            baseline,
                            "--focus",
                            focus,
                            "--format",
                            "html",
                            "--output",
                            str(report_root / f"{label}.html"),
                        ],
                    }
                    stream.write(("," if count else "") + json.dumps(job, ensure_ascii=False))
                    count += 1
                stream.write("]}")
        temporary.replace(destination)
        return count
    finally:
        if remote is not None:
            remote.close()
        database.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("_") or "comparison"
