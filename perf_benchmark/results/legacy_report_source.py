from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from perf_benchmark.results.schema import initialize_schema
from perf_benchmark.results.models import ReportSource

_STAT = re.compile(
    r"^(mean|median|std|min|max|P90|P95|P99)_(TTFT|TPOT|ITL|E2EL|decode_throughput|prefill_throughput)$",
    re.I,
)
_FAMILY = {
    "ttft": "ttft",
    "tpot": "tpot",
    "itl": "itl",
    "e2el": "e2e",
    "decode_throughput": "decode_throughput",
    "prefill_throughput": "prefill_throughput",
}


@contextmanager
def canonical_report_database(args) -> Iterator[Path]:
    source = args.source
    raw_path = args.db_path or args.db
    path = Path(raw_path) if source == ReportSource.SQLITE and raw_path else None
    if source == ReportSource.SQLITE and (path is None or not path.is_file()):
        raise ValueError("sqlite export requires an existing --db-path or --db")
    if source != ReportSource.SQLITE and not args.cases:
        raise ValueError("legacy file/MySQL export requires --cases")
    if path and _is_canonical(path):
        yield path
        return
    fd, name = tempfile.mkstemp(prefix="perf-report-", suffix=".db")
    os.close(fd)
    temporary = Path(name)
    try:
        with sqlite3.connect(temporary) as target:
            initialize_schema(target)
            _import_rows(
                target,
                _rows(args),
                set(args.cases or ()),
                args.question_label,
                args.group_by_run_tag,
                set(args.run_tags or ()),
            )
        yield temporary
    finally:
        temporary.unlink(missing_ok=True)


def _is_canonical(path: Path) -> bool:
    try:
        with sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True) as connection:
            return {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('runs','trials')"
                )
            } == {"runs", "trials"}
    except sqlite3.Error:
        return False


def _rows(args) -> Iterator[Mapping[str, Any]]:
    if args.source == ReportSource.FILE:
        if not args.file:
            raise ValueError("file export requires --file")
        path = Path(args.file)
        if path.suffix.lower() == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as stream:
                yield from csv.DictReader(stream)
            return
        try:
            import openpyxl
        except ImportError as error:
            raise RuntimeError("Excel import requires the datasets extra") from error
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook.active
            values = sheet.iter_rows(values_only=True)
            header = tuple(str(value) for value in next(values))
            for row in values:
                yield dict(zip(header, row))
        finally:
            workbook.close()
        return
    if args.source == ReportSource.SQLITE:
        uri = f"file:{Path(args.db_path or args.db).resolve()}?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            cursor = connection.execute("SELECT * FROM summary_data")
            while batch := cursor.fetchmany(1000):
                yield from map(dict, batch)
        return
    try:
        import pymysql
    except ImportError as error:
        raise RuntimeError("MySQL import requires pymysql") from error
    if not args.db:
        raise ValueError("MySQL export requires --db")
    connection = pymysql.connect(
        host=args.host,
        port=args.port,
        user=args.user,
        password=args.password,
        database=args.db,
        cursorclass=pymysql.cursors.DictCursor,
    )
    try:
        with connection.cursor() as cursor:
            placeholders = ",".join(("%s",) * len(args.cases))
            where, params = f"case_id IN ({placeholders})", list(args.cases)
            if args.question_label:
                where += " AND question_label=%s"
                params.append(args.question_label)
            cursor.execute(f"SELECT * FROM metrics_data WHERE {where}", params)
            while batch := cursor.fetchmany(1000):
                yield from batch
    finally:
        connection.close()


def _import_rows(
    connection: sqlite3.Connection,
    rows: Iterator[Mapping[str, Any]],
    selected: set[str],
    question_label: str | None,
    group_tags: bool,
    selected_tags: set[str],
) -> None:
    runs, count = set(), 0
    for row in rows:
        source_case = str(row.get("case_id") or "")
        if not source_case or selected and source_case not in selected:
            continue
        if question_label and str(row.get("question_label") or "") != question_label:
            continue
        tag = str(row.get("run_tag") or "untagged")
        if selected_tags and tag not in selected_tags:
            continue
        case = f"{source_case}::{tag}" if group_tags else source_case
        if case not in runs:
            config = {
                "target": {"model": str(row.get("model") or case)},
                "metadata": _metadata(row),
            }
            connection.execute(
                "INSERT INTO runs(run_id,status,effective_config_json,manifest_json) "
                "VALUES (?,'completed',?,'{}')",
                (case, json.dumps(config)),
            )
            runs.add(case)
        count += 1
        workload = {"batch": _value(row.get("batch"))}
        for name in ("question_label",) if group_tags else ("question_label", "run_tag"):
            if row.get(name) not in (None, ""):
                workload[name] = str(row[name])
        connection.execute(
            "INSERT INTO trials(trial_id,run_id,status,workload_kind,workload_config_json,summary_json) "
            "VALUES (?,?,'completed','legacy-export',?,?)",
            (f"legacy-{count}", case, json.dumps(workload), json.dumps(_summary(row))),
        )
    if not count:
        raise ValueError("no matching legacy report rows")


def _summary(row: Mapping[str, Any]) -> dict[str, Any]:
    result = {str(key): _value(value) for key, value in row.items()}
    if "output_throughput" in result:
        result["output_token_throughput"] = result["output_throughput"]
    for name, value in tuple(result.items()):
        match = _STAT.match(name)
        if match and isinstance(value, (int, float)):
            statistic, family = match.groups()
            result.setdefault(_FAMILY[family.lower()], {})[statistic.lower()] = value
    return result


def _metadata(row: Mapping[str, Any]) -> dict[str, Any]:
    names = (
        "arch",
        "gpu",
        "gpu_num",
        "replicas",
        "model",
        "backend",
        "mode",
        "dataset_type",
        "base_url",
        "other_params",
        "software_info",
        "hardware_info",
    )
    return {name: _value(row[name]) for name in names if row.get(name) not in (None, "")}


def _value(value: Any) -> Any:
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value).strip()
    try:
        number = float(text)
        return int(number) if number.is_integer() else number
    except ValueError:
        return text
