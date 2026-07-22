from __future__ import annotations

import hashlib
import json
import pickle
import re
import random
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from perf_benchmark.application import prepare_dataset
from perf_benchmark.config import load_effective_config
from perf_benchmark.core.models import ChatInput, CompletionInput
from perf_benchmark.datasets.serde import input_to_obj, request_from_json
from perf_benchmark.datasets.store import connect
from perf_benchmark.tokenizer_repository import resolve_dataset_tokenizer

DATASET_TOOL_COMMANDS = {
    "normalize",
    "convert-longbench",
    "convert-zhuge-loogle",
    "profile-system-prompts",
    "match-system-prompts",
    "resample-xlsx",
    "run-plan",
    "discover-comparisons",
}
_SENSITIVE_TEXT = (
    (
        re.compile(r"\bhttps?://(?:github\.com|gitee\.com|gitlab\.[\w.-]+)/[^\s)\]\"'<>]+"),
        "<REPO_URL>",
    ),
    (
        re.compile(r"\bhttps?://[\w.-]+\.(?:internal|local|corp)(?::\d+)?(?:/[^\s)\]\"'<>]*)?"),
        "<REPO_URL>",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<EMAIL>"),
    (re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "<PHONE>"),
    (re.compile(r"\b[A-Za-z]:[\\/](?:[^\s<>|*&|?:\"\\\n]+[\\/]?)+"), "<FILE_PATH>"),
    (re.compile(r"@(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+"), "<FILE_PATH>"),
    (
        re.compile(r"(?<![A-Za-z0-9])/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]*[A-Za-z0-9_-]"),
        "<FILE_PATH>",
    ),
)


def add_dataset_tool_arguments(subparsers) -> None:
    parser = subparsers.add_parser("normalize")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--assign-token-name", action="store_true")
    parser.add_argument("--skip-tools", action="store_true")
    parser.add_argument("--desensitize-system", action="store_true")
    parser.add_argument("--limit", type=int)
    longbench = subparsers.add_parser("convert-longbench")
    longbench.add_argument("--input-dir", required=True)
    longbench.add_argument("--templates", required=True)
    longbench.add_argument("--output", required=True)
    longbench.add_argument("--min-chars", type=int, default=20_000)
    longbench.add_argument("--max-chars", type=int, default=50_000)
    zhuge = subparsers.add_parser("convert-zhuge-loogle")
    zhuge.add_argument("--input-dir", required=True)
    zhuge.add_argument("--output", required=True)
    zhuge.add_argument("--merge")
    zhuge.add_argument("--deduplicate", action="store_true")
    profile = subparsers.add_parser("profile-system-prompts")
    profile.add_argument("--reference", required=True)
    profile.add_argument("--target", required=True)
    profile.add_argument("--output", required=True)
    match = subparsers.add_parser("match-system-prompts")
    match.add_argument("--input-dir", required=True)
    match.add_argument("--output-dir", required=True)
    match.add_argument("--distribution", required=True)
    match.add_argument("--seed", type=int, default=42)
    resample = subparsers.add_parser("resample-xlsx")
    resample.add_argument("--input", required=True)
    resample.add_argument("--output", required=True)
    resample.add_argument("--sheet", default="详细数据")
    resample.add_argument("--rows", type=int, required=True)
    resample.add_argument("--seed", type=int, default=42)
    resample.add_argument("--jitter-percent", type=float, default=0.15)
    plan = subparsers.add_parser("run-plan")
    plan.add_argument("--file", required=True)
    plan.add_argument("--dry-run", action="store_true")
    discover = subparsers.add_parser("discover-comparisons")
    discover.add_argument("--output", required=True)
    discover.add_argument("--report-dir", required=True)
    discover.add_argument("--focus-backend", required=True)
    discover.add_argument("--baseline-backend", required=True)


def run_dataset_tool(args) -> int:
    if args.command == "convert-longbench":
        convert_longbench(
            args.input_dir, args.templates, args.output, args.min_chars, args.max_chars
        )
        return 0
    if args.command == "convert-zhuge-loogle":
        convert_zhuge_to_loogle(args.input_dir, args.output, args.merge, args.deduplicate)
        return 0
    if args.command == "profile-system-prompts":
        profile_system_prompts(args.reference, args.target, args.output)
        return 0
    if args.command == "match-system-prompts":
        match_system_prompts(args.input_dir, args.output_dir, args.distribution, args.seed)
        return 0
    if args.command == "resample-xlsx":
        resample_xlsx(
            args.input, args.output, args.sheet, args.rows, args.seed, args.jitter_percent
        )
        return 0
    if args.command == "run-plan":
        from perf_benchmark.orchestration import run_plan

        return run_plan(args)
    if args.command == "discover-comparisons":
        from perf_benchmark.orchestration import discover_comparison_plan

        discover_comparison_plan(
            args.output, args.report_dir, args.focus_backend, args.baseline_backend
        )
        return 0
    export_openai_messages(
        load_effective_config(args.config),
        args.output,
        assign_token_name=args.assign_token_name,
        skip_tools=args.skip_tools,
        desensitize_system=args.desensitize_system,
        limit=args.limit,
    )
    return 0


def export_openai_messages(
    config,
    output: str | Path,
    *,
    assign_token_name: bool = False,
    skip_tools: bool = False,
    desensitize_system: bool = False,
    limit: int | None = None,
) -> int:
    if limit is not None and limit <= 0:
        raise ValueError("normalize limit must be positive")
    dataset = resolve_dataset_tokenizer(config.dataset, config.target.model)
    pipeline, prepare_config, prepared = prepare_dataset(
        dataset, config.workload, cache_policy="run-scoped"
    )
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(f"{destination.suffix}.tmp")
    count = 0
    try:
        with closing(connect(prepared.store_uri, read_only=True)) as connection:
            rows = connection.execute(
                "SELECT source_rank, unit_id, user_key, group_key, 0 ordinal, request_json "
                "FROM workload_units WHERE kind='request' UNION ALL "
                "SELECT u.source_rank, t.unit_id, u.user_key, u.group_key, t.ordinal, "
                "t.request_json FROM workload_turns t JOIN workload_units u USING(unit_id) "
                "ORDER BY source_rank, ordinal"
            )
            with temporary.open("w", encoding="utf-8") as stream:
                for row in rows:
                    if limit is not None and count >= limit:
                        break
                    record = _openai_record(
                        request_from_json(row["request_json"]),
                        row["group_key"],
                        row["user_key"],
                        row["ordinal"],
                        assign_token_name,
                        skip_tools,
                        desensitize_system,
                    )
                    stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
                    stream.write("\n")
                    count += 1
        temporary.replace(destination)
        return count
    finally:
        temporary.unlink(missing_ok=True)
        pipeline.release(prepared, prepare_config)


def _openai_record(
    request, conversation_id, user_key, ordinal, assign_token_name, skip_tools, desensitize_system
):
    if isinstance(request.input, ChatInput):
        body = input_to_obj(request.input)
        body.pop("kind")
        for tool in body.get("tools", ()):
            function = tool.get("function")
            if isinstance(function, dict):
                function.setdefault("parameters", {"type": "object", "properties": {}})
        if skip_tools:
            body.pop("tools", None)
            body.pop("tool_choice", None)
        if desensitize_system:
            for message in body["messages"]:
                if message["role"] == "system":
                    message["content"] = _desensitize_content(message.get("content"))
    elif isinstance(request.input, CompletionInput):
        body = {"messages": [{"role": "user", "content": request.input.prompt}]}
    else:
        raise ValueError("normalize to openai-messages only supports chat/completion inputs")
    record = {
        "id": request.source_request_id,
        **body,
        "usage": {
            "prompt_tokens": request.expected_input_tokens,
            "completion_tokens": request.max_output_tokens,
        },
    }
    if conversation_id is not None:
        record.update(conversation_id=conversation_id, sequence=ordinal)
    if user_key is not None:
        record["token_name"] = user_key
    elif assign_token_name:
        first_user = next(
            (
                message.get("content")
                for message in body["messages"]
                if message.get("role") == "user"
            ),
            None,
        )
        if first_user is not None:
            encoded = json.dumps(first_user, ensure_ascii=False, sort_keys=True).encode()
            record["token_name"] = f"task_{hashlib.sha256(encoded).hexdigest()[:16]}"
    if request.historical_created_at is not None:
        record["created"] = request.historical_created_at.timestamp()
    if request.historical_completed_at is not None:
        record["completed_at"] = request.historical_completed_at.timestamp()
    return record


def desensitize(text: str) -> str:
    for pattern, replacement in _SENSITIVE_TEXT:
        text = pattern.sub(replacement, text)
    return text


def _desensitize_content(value):
    if isinstance(value, str):
        return desensitize(value)
    if isinstance(value, list):
        return [_desensitize_content(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _desensitize_content(item) if key in {"text", "content"} else item
            for key, item in value.items()
        }
    return value


def convert_longbench(input_dir, templates, output, minimum: int, maximum: int) -> int:
    if minimum < 0 or maximum < minimum:
        raise ValueError("LongBench character bounds are invalid")
    source = Path(input_dir)
    if not source.is_dir():
        raise ValueError(f"LongBench input directory does not exist: {source}")
    template_map = json.loads(Path(templates).read_text(encoding="utf-8"))
    if not isinstance(template_map, dict):
        raise ValueError("LongBench templates must contain an object")

    def records():
        for path in sorted(source.glob("*.jsonl")):
            if path.name.endswith("_e.jsonl") or path.stem not in template_map:
                continue
            template = template_map[path.stem]
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        prompt = template.format(**json.loads(line))
                    except (IndexError, KeyError, json.JSONDecodeError):
                        continue
                    if minimum <= len(prompt) <= maximum:
                        yield {"question": prompt}

    return _write_jsonl(records(), output)


def convert_zhuge_to_loogle(input_dir, output, merge=None, deduplicate=False) -> int:
    source = Path(input_dir)
    if not source.is_dir():
        raise ValueError(f"Zhuge input directory does not exist: {source}")

    def converted():
        if merge:
            with Path(merge).open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        yield json.loads(line)
        for path in sorted(source.glob("*.json")):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
                messages = value["original_prompt"]
            except (KeyError, json.JSONDecodeError, OSError):
                continue
            system = next(
                (
                    _message_text(item.get("content"))
                    for item in messages
                    if item.get("role") == "system"
                ),
                "",
            )
            turns = [
                (item.get("role"), _message_text(item.get("content")))
                for item in messages
                if item.get("role") in {"user", "assistant"}
                and not _message_text(item.get("content"))
                .strip()
                .startswith("Please also follow these instructions")
            ]
            pairs = [
                {"Q": text, "A": turns[index + 1][1]}
                for index, (role, text) in enumerate(turns[:-1])
                if role == "user" and turns[index + 1][0] == "assistant"
            ]
            if system and pairs:
                yield {"input": system, "qa_pairs": repr(pairs)}

    records = converted()
    if deduplicate:
        records = _deduplicate(records, Path(output).parent)
    return _write_jsonl(records, output)


def _message_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(item.get("text", "")) for item in value if isinstance(item, dict))
    return ""


def _deduplicate(records, directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(prefix=".dedupe-", suffix=".db", dir=directory, delete=False)
    file.close()
    database = Path(file.name)
    try:
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE seen(digest TEXT PRIMARY KEY)")
            for record in records:
                digest = hashlib.sha256(str(record.get("input", "")).encode()).hexdigest()
                if connection.execute("INSERT OR IGNORE INTO seen VALUES (?)", (digest,)).rowcount:
                    yield record
    finally:
        database.unlink(missing_ok=True)


def _write_jsonl(records, output) -> int:
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(f"{destination.suffix}.tmp")
    count = 0
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                count += 1
        temporary.replace(destination)
        return count
    finally:
        temporary.unlink(missing_ok=True)


def profile_system_prompts(reference, target, output) -> None:
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(
        prefix=".system-profile-", suffix=".db", dir=destination.parent, delete=False
    )
    file.close()
    database = Path(file.name)
    samples = {}
    try:
        with sqlite3.connect(database) as connection:
            connection.execute(
                "CREATE TABLE facts(dataset TEXT, kind TEXT, value TEXT, weight INTEGER, "
                "PRIMARY KEY(dataset,kind,value))"
            )
            connection.execute(
                "CREATE TABLE tokens(dataset TEXT, name TEXT, custom INTEGER, "
                "PRIMARY KEY(dataset,name))"
            )
            totals = {
                name: _scan_system_prompts(connection, name, Path(path), samples)
                for name, path in (("claude_test", reference), ("swe_bench", target))
            }
            summary = {
                name: _system_summary(connection, name, totals[name], samples.get(name, []))
                for name in totals
            }
        json_path = destination.with_name(f"{destination.stem}_distribution.json")
        json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = [
            "# System Prompt Distribution",
            "",
            "| dataset | total | no system |",
            "|---|---:|---:|",
        ]
        lines.extend(
            f"| {name} | {value['total']} | {value['no_system']} |"
            for name, value in summary.items()
        )
        destination.write_text("\n".join(lines) + "\n", encoding="utf-8")
    finally:
        database.unlink(missing_ok=True)


def _scan_system_prompts(connection, name: str, source: Path, samples) -> tuple[int, int]:
    if not source.is_dir():
        raise ValueError(f"system prompt dataset directory does not exist: {source}")
    total = missing = 0
    samples[name] = []
    for path in sorted(source.glob("*.json")):
        total += 1
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            message = next(item for item in value["messages"] if item.get("role") == "system")
        except (KeyError, StopIteration, json.JSONDecodeError, OSError):
            missing += 1
            continue
        items = _system_text_items(message.get("content"))
        header = items[0] if items else ""
        version = _header_field(header, "cc_version") or "NONE"
        for kind, fact in (
            ("version", version),
            ("entrypoint", _header_field(header, "cc_entrypoint") or "NONE"),
            ("text_items", str(len(items))),
        ):
            connection.execute(
                "INSERT INTO facts VALUES (?,?,?,1) ON CONFLICT DO UPDATE SET weight=weight+1",
                (name, kind, fact),
            )
        custom = bool(len(items) >= 3 and _custom_system_prompt(items[2]))
        token_name = value.get("token_name")
        if token_name:
            connection.execute(
                "INSERT INTO tokens VALUES (?,?,?) ON CONFLICT DO UPDATE SET "
                "custom=MAX(custom,excluded.custom)",
                (name, str(token_name), custom),
            )
        if custom and len(samples[name]) < 50:
            samples[name].append(desensitize(items[2]))
    return total, missing


def _system_summary(connection, name, totals, samples):
    total, missing = totals
    versions = connection.execute(
        "SELECT value,weight FROM facts WHERE dataset=? AND kind='version' ORDER BY weight DESC",
        (name,),
    ).fetchall()
    token_total, token_custom = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(custom),0) FROM tokens WHERE dataset=?", (name,)
    ).fetchone()
    none = next((weight for value, weight in versions if value == "NONE"), 0)
    return {
        "total": total,
        "no_system": missing,
        "cc_version_freq": [[value, weight] for value, weight in versions if value != "NONE"],
        "cc_version_none_pct": none / total if total else 0,
        "custom_system_prompt_samples": {"custom": samples},
        "custom_system_prompt_token_name_pct": token_custom / token_total if token_total else 0,
    }


def match_system_prompts(input_dir, output_dir, distribution, seed: int) -> int:
    source, destination = Path(input_dir), Path(output_dir)
    if not source.is_dir():
        raise ValueError(f"system prompt input directory does not exist: {source}")
    config = json.loads(Path(distribution).read_text(encoding="utf-8"))["claude_test"]
    versions = config["cc_version_freq"]
    samples = [
        text for group in config.get("custom_system_prompt_samples", {}).values() for text in group
    ]
    destination.mkdir(parents=True, exist_ok=True)
    count = 0
    for path in sorted(source.glob("*.json")):
        value = json.loads(path.read_text(encoding="utf-8"))
        token_name = str(value.get("token_name") or path.name)
        rng = random.Random(seed + int(hashlib.sha256(token_name.encode()).hexdigest()[:16], 16))
        version = (
            ""
            if not versions or rng.random() < config.get("cc_version_none_pct", 0)
            else _weighted(rng, versions)
        )
        inject = samples and rng.random() < config.get("custom_system_prompt_token_name_pct", 0)
        _rewrite_system_prompt(
            value, version, samples[rng.randrange(len(samples))] if inject else ""
        )
        temporary = destination / f".{path.name}.tmp"
        try:
            temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            temporary.replace(destination / path.name)
        finally:
            temporary.unlink(missing_ok=True)
        count += 1
    return count


def _weighted(rng, values) -> str:
    return rng.choices([value for value, _ in values], [weight for _, weight in values], k=1)[0]


def _rewrite_system_prompt(value, version: str, custom: str) -> None:
    messages = value.get("messages", ())
    system = next((item for item in messages if item.get("role") == "system"), None)
    if system is None or not isinstance(system.get("content"), list):
        return
    blocks = [
        item for item in system["content"] if isinstance(item, dict) and item.get("type") == "text"
    ]
    if not blocks:
        return
    header = blocks[0].get("text", "")
    fields = {name: _header_field(header, name) for name in ("cc_entrypoint", "cc_is_subagent")}
    parts = [f"cc_version={version};"] if version else []
    parts.extend(f"{name}={item};" for name, item in fields.items() if item)
    blocks[0]["text"] = "x-anthropic-billing-header:" + (" " + " ".join(parts) if parts else "")
    if custom:
        system["content"].append({"type": "text", "text": custom})


def _system_text_items(content) -> list[str]:
    if not isinstance(content, list):
        return [content] if isinstance(content, str) else []
    return [
        str(item.get("text", ""))
        for item in content
        if isinstance(item, dict) and item.get("type") == "text"
    ]


def _header_field(header: str, name: str) -> str:
    match = re.search(rf"{name}=([^;\s]+)", header)
    return match.group(1) if match else ""


def _custom_system_prompt(text: str) -> bool:
    standard = (
        "You are an interactive agent",
        "You are an interactive CLI tool",
        "# auto memory",
        "# Session-specific guidance",
        "You have been invoked in the following environment",
        "You are a file search specialist",
        "You are an agent for Claude Code",
    )
    return bool(text.strip() and not text.lstrip().startswith(standard))


def resample_xlsx(source, output, sheet_name: str, rows: int, seed: int, jitter: float) -> int:
    if rows <= 0 or not 0 <= jitter < 1:
        raise ValueError("XLSX rows must be positive and jitter must be in [0, 1)")
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("XLSX resampling requires the datasets extra") from error
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(
        prefix=".xlsx-rows-", suffix=".db", dir=destination.parent, delete=False
    )
    file.close()
    database = Path(file.name)
    temporary = destination.with_suffix(".tmp.xlsx")
    source_book = openpyxl.load_workbook(source, read_only=True, data_only=False)
    target_book = openpyxl.Workbook(write_only=True)
    generated = 0
    try:
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE source_rows(row_id INTEGER PRIMARY KEY, value BLOB)")
            for source_sheet in source_book.worksheets:
                target_sheet = target_book.create_sheet(source_sheet.title)
                header = None
                source_count = 0
                for index, values in enumerate(source_sheet.iter_rows(values_only=True)):
                    values = list(values)
                    if source_sheet.title == "统计摘要" and index == 1 and len(values) > 1:
                        values[1] = rows
                    target_sheet.append(values)
                    if source_sheet.title != sheet_name:
                        continue
                    if header is None:
                        header = values
                    else:
                        connection.execute(
                            "INSERT INTO source_rows(value) VALUES (?)", (pickle.dumps(values),)
                        )
                        source_count += 1
                if source_sheet.title == sheet_name:
                    if not source_count:
                        raise ValueError(f"XLSX sheet has no data rows: {sheet_name}")
                    if rows < source_count:
                        raise ValueError("XLSX target rows must preserve all source rows")
                    rng = random.Random(seed)
                    for ordinal in range(source_count + 1, rows + 1):
                        row_id = rng.randint(1, source_count)
                        value = pickle.loads(
                            connection.execute(
                                "SELECT value FROM source_rows WHERE row_id=?", (row_id,)
                            ).fetchone()[0]
                        )
                        if value and isinstance(value[0], (int, float)):
                            value[0] = ordinal
                        for column, name in enumerate(header or ()):
                            if any(
                                key in str(name).lower()
                                for key in ("ttft", "tpot", "tps", "处理时间")
                            ):
                                item = value[column]
                                if isinstance(item, (int, float)) and not isinstance(item, bool):
                                    value[column] = item * (1 + rng.uniform(-jitter, jitter))
                        target_sheet.append(value)
                        generated += 1
        if sheet_name not in source_book.sheetnames:
            raise ValueError(f"XLSX sheet does not exist: {sheet_name}")
        target_book.save(temporary)
        temporary.replace(destination)
        return generated
    finally:
        source_book.close()
        database.unlink(missing_ok=True)
        temporary.unlink(missing_ok=True)
