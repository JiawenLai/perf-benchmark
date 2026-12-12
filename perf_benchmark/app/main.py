from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import signal
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

import yaml
if sys.platform == "win32":
    from asyncio import run as run_async
else:
    from uvloop import run as run_async

from perf_benchmark import __version__
from perf_benchmark.app.config import load_config
from perf_benchmark.core.errors import PipelineError
from perf_benchmark.core.launch_environment import launch_environment
from perf_benchmark.core.validation import random_seed
from perf_benchmark.pipeline.coordinator import Coordinator


_TASK_EXPORTS = {"html": "report.html", "telemetry": "telemetry.json", "shareable": "shareable-report"}


def _goodput_slo(pair: str) -> tuple[str, float]:
    from perf_benchmark.plugins.metrics.standard.goodput import parse_goodput_pair

    try:
        return parse_goodput_pair(pair)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


class _GoodputAction(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        parsed: dict[str, float] = {}
        for name, value in values:
            if name in parsed:
                parser.error(f"duplicate --goodput key: {name}")
            parsed[name] = value
        setattr(namespace, self.dest, parsed)


def apply_goodput_flag(config: dict, slos: dict[str, float] | None) -> None:
    """Inject ``--goodput`` into standard metrics settings. Absent flag is a no-op."""
    if not slos:
        return
    pipeline = config.get("pipeline")
    if not isinstance(pipeline, dict):
        raise ValueError("--goodput requires pipeline settings")
    metrics = pipeline.get("metrics")
    if not isinstance(metrics, dict):
        raise ValueError("--goodput requires pipeline.metrics")
    if metrics.get("plugin", "standard") != "standard":
        raise ValueError("--goodput requires the standard metrics plugin")
    settings = metrics.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("metrics settings must be an object")
    if "goodput_slos" in settings:
        raise ValueError("metrics.settings.goodput_slos is already set")
    metrics["plugin"] = "standard"
    metrics["settings"] = {**settings, "goodput_slos": dict(slos)}


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="perf-benchmark")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("config", type=Path)
    run.add_argument("--output-database", type=Path)
    run.add_argument("--task-id", help="Registered workbench task ID")
    run.add_argument("--task-name", help="Display name of the registered workbench task")
    run.add_argument("--tui", action="store_true")
    run.add_argument("--prometheus-url", default="http://127.0.0.1:9090")
    run.add_argument(
        "--goodput",
        nargs="+",
        type=_goodput_slo,
        action=_GoodputAction,
        default=None,
        metavar="KEY:VALUE",
        help="SLOs for request goodput as KEY:VALUE in milliseconds. "
        "KEY is ttft, tpot, or e2el. A request is good only if it succeeds "
        "and meets every listed SLO. Example: --goodput ttft:2000 tpot:100 e2el:20000",
    )
    fast = commands.add_parser(
        "fast-run",
        help="High-throughput CLI runner (Rust zero-GIL hot loop + Parquet/JSON data output, no SQLite/HTML)",
    )
    fast.add_argument("config", type=Path)
    fast.add_argument("--output-dir", type=Path, help="Output directory for summary.json and Parquet data")
    fast.add_argument("--concurrency", type=int, help="Override scheduler max_concurrency")
    fast.add_argument("--duration", type=float, help="Override scheduler stop.duration_s (seconds)")
    fast.add_argument("--sessions", type=int, help="Override scheduler stop.session_count")
    fast.add_argument("--rate", type=float, help="Override scheduler request_rate (req/s)")
    fast.add_argument("--url", help="Override executor base_url")
    fast.add_argument("--model", help="Override executor model")
    fast.add_argument("--header", action="append", help="Add/override HTTP header as KEY:VALUE (repeatable)")
    fast.add_argument("--no-itl", action="store_true", help="Skip writing per-event itl.parquet (keep per-request mean)")
    fast.add_argument(
        "--goodput",
        nargs="+",
        type=_goodput_slo,
        action=_GoodputAction,
        default=None,
        metavar="KEY:VALUE",
        help="SLOs for request goodput as KEY:VALUE in milliseconds (ttft/tpot/e2el).",
    )
    tui = commands.add_parser("tui")
    tui.add_argument("--url", default="http://127.0.0.1:8088")
    experiment = commands.add_parser("experiment")
    experiment.add_argument("config", type=Path)
    compare = commands.add_parser("compare")
    compare.add_argument("baseline", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("--config", type=Path, required=True)
    compare.add_argument("--output", type=Path, required=True)
    report = commands.add_parser("report")
    report.add_argument("database", type=Path)
    report.add_argument("--output", type=Path, required=True)
    report.add_argument("--grafana-url", default="")
    observe = commands.add_parser("observe")
    observe.add_argument("database", type=Path)
    observe.add_argument("--config", type=Path)
    results = commands.add_parser("results")
    result_commands = results.add_subparsers(dest="results_command", required=True)
    cleanup = result_commands.add_parser("cleanup")
    cleanup.add_argument("--root", type=Path, required=True)
    archive = result_commands.add_parser("archive")
    archive.add_argument("database", type=Path)
    analyze = result_commands.add_parser("analyze")
    analyze.add_argument("archives", nargs="+", type=Path)
    analyze.add_argument("--sql", required=True)
    analyze.add_argument("--details", action="store_true")
    serve = result_commands.add_parser("serve")
    serve.add_argument("--config-root", type=Path)
    serve.add_argument("--root", type=Path, required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8088)
    serve.add_argument("--prometheus-url", default="http://127.0.0.1:9090")
    serve.add_argument("--tempo-url", default="http://127.0.0.1:3200")
    serve.add_argument("--grafana-url", help="Browser-visible Grafana URL for diagnostic navigation")
    serve.add_argument("--grafana-health-url", help="Internal health URL for Grafana readiness")
    dataset = commands.add_parser("dataset")
    operations = dataset.add_subparsers(dest="dataset_command", required=True)
    for name in ("stats", "generate", "compare", "prepare-trace", "inspect"):
        operation = operations.add_parser(name)
        operation.add_argument("config", type=Path)
        if name not in {"compare", "inspect"}:
            operation.add_argument("--output", type=Path, required=True)
    return root


@contextmanager
def _task_lease(task_id, task_name, database):
    if task_id is None and task_name is None:
        yield
        return
    from perf_benchmark.app.redaction import contains_secret
    from perf_benchmark.app.task_records import read_record
    from perf_benchmark.app.task_stop import watch_request
    from perf_benchmark.app.task_retention import task_directory, task_lease

    if not isinstance(task_name, str) or not task_name.strip() or not task_name.isprintable() or contains_secret(task_name):
        raise ValueError("managed run requires a printable, credential-free --task-name")
    if task_id is None or database is None:
        raise ValueError("managed run requires --task-id and --output-database")
    root = database.absolute().parent.parent.parent.resolve()
    directory = task_directory(root, task_id)
    if (database.parts[-3:] != ("runs", task_id, "results.sqlite")
            or database.is_symlink() or database.resolve() != directory / "results.sqlite"):
        raise ValueError("managed database must be runs/<task-id>/results.sqlite")
    with task_lease(root, task_id):
        record = read_record(directory)
        if record.get("name") != task_name or record.get("status") not in {"starting", "running"}:
            raise ValueError("managed run does not match its task registration")
        outputs = {*_TASK_EXPORTS.values(), "lifecycle.json"}
        if any(entry.name.startswith("results.sqlite") or entry.name in outputs for entry in directory.iterdir()):
            raise ValueError("managed output paths must be unused at launch")
        with watch_request(directory):
            yield record


def _bind_outputs(config, database, *, managed, replay=False):
    database = database.resolve()
    saver = config["pipeline"].get("saver", {})
    settings = dict(saver.get("settings", {})) if saver.get("plugin") == "sqlite" else {}
    config["pipeline"]["saver"] = {"plugin": "sqlite", "settings": {**settings, "path": str(database)}}
    outputs = {"html": Path(str(database) + ".html")}
    if managed:
        outputs = {name: database.parent / filename for name, filename in _TASK_EXPORTS.items()}
    elif replay:
        outputs = {name: database.with_name(f"{database.stem}-{filename}") for name, filename in _TASK_EXPORTS.items()}
    if managed or replay:
        lifecycle = database.parent / "lifecycle.json" if managed else database.with_suffix(".lifecycle.json")
        for binding in (config.get("hooks") or {}).get("events", {}).get("run.completed", []):
            if binding.get("hook") == "lifecycle":
                binding.setdefault("settings", {})["output"] = str(lifecycle)
    for binding in config["pipeline"].get("exporter", {}).get("plugins", []):
        if (output := outputs.get(binding.get("plugin"))) is not None:
            binding.setdefault("settings", {})["output"] = str(output)


async def run_config(path: Path, output_database: Path | None = None, *, tui=False,
                     prometheus_url="http://127.0.0.1:9090", goodput=None, task_id=None, task_name=None) -> int:
    from .launch_record import FORM_CREDENTIAL_NAMES_ENV, replay_options, save_launch_record

    with _task_lease(task_id, task_name, output_database) as registration:
        temporary_launch = task_id is not None and path == output_database.parent / ".launch.yaml"
        form_credential_names = ()
        try:
            config, base_dir = load_config(path)
            if temporary_launch:
                from .workbench_presets import INSPECTOR_KEY_ENV, KEY_ENV

                base_dir = Path(os.environ.get("PERF_WORKBENCH_TEMPLATE_DIR", base_dir))
                form_credential_names = {KEY_ENV, INSPECTOR_KEY_ENV}.intersection(
                    os.environ.get(FORM_CREDENTIAL_NAMES_ENV, "").split(","),
                )
        finally:
            if temporary_launch:
                path.unlink(missing_ok=True)
        replay = replay_options(config)
        credentials = tokenizer_root = None
        if replay is not None:
            base_dir, credentials, tokenizer_root = replay
            if output_database is None:
                output_database = Path(mkdtemp(prefix="perf-run-", dir=path.resolve().parent)) / "results.sqlite"
        with launch_environment(credentials):
            apply_goodput_flag(config, goodput)
            if task_id is not None:
                config["name"] = task_name
            if output_database is not None:
                _bind_outputs(config, output_database, managed=task_id is not None, replay=replay is not None)
            generated = config.get("generate_dataset")
            if isinstance(generated, dict):
                generated["seed"] = random_seed(generated.get("seed", 0))
            if "generate_dataset" in config and tokenizer_root is None:
                from .workbench_presets import WORK

                tokenizer_root = WORK / "tokenizer"
            if registration is not None:
                await asyncio.to_thread(save_launch_record, output_database.parent, config, base_dir,
                                        form_credential_names, tokenizer_root)
            if "generate_dataset" in config:
                if task_id is None and replay is None:
                    raise ValueError("此场景通过网页生成数据集。命令行可使用 dataset generate 后再运行压测。")
                from .workbench_prefix import prepare
                if task_id is None:
                    with TemporaryDirectory(prefix="perf-generated-") as directory:
                        await asyncio.to_thread(prepare, config, Path(directory), tokenizer_root)
                        return await _run(config, base_dir, tui, prometheus_url, task_id)
                await asyncio.to_thread(prepare, config, output_database.resolve().parent, tokenizer_root)
            return await _run(config, base_dir, tui, prometheus_url, task_id)


async def _run(config, base_dir, tui, prometheus_url, task_id):
    display = None
    if tui:
        from perf_benchmark.app.live_tui import LiveDisplay
        from perf_benchmark.core.observation import ObservationSettings
        from perf_benchmark.runtime.observation import ObservationRuntime
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise ValueError("--tui requires an interactive terminal")
        config["observation"] = {**config.get("observation", {}), "enabled": True}
        ObservationRuntime.validate(ObservationSettings.parse(config["observation"], base_dir=base_dir))
        display = LiveDisplay(prometheus_url)
    try:
        if display is not None:
            await display.start()
        run = await execute_config(config, base_dir, live_display=display, run_id=task_id)
    finally:
        if display is not None:
            try:
                await display.stop()
            except Exception as exc:
                print(f"TUI cleanup failed: {exc}", file=sys.stderr)
    print(json.dumps({
        "run_id": run.id,
        "status": run.status,
        "metrics": run.metrics,
        "artifacts": run.artifacts,
    }, ensure_ascii=False))
    return 0 if run.status == "succeeded" else 1


async def execute_config(config, base_dir, cancellation=None, live_display=None, *, run_id: str | None = None):
    from perf_benchmark.app.evidence import apply_gpu_count, conditions, quality
    from perf_benchmark.app.preparation import ServicePreparation, ApplicationPreparation
    from perf_benchmark.integrations.prefix_cache_observation import PrefixCacheSettings
    from perf_benchmark.runtime.cancellation import CancellationToken

    application = config.get("application", {})
    if set(application) - {"conditions", "quality", "preparation", "prefix_cache"}:
        raise ValueError("unknown application setting")
    prefix_cache = PrefixCacheSettings.parse(application["prefix_cache"]) if "prefix_cache" in application else None
    evidence = await asyncio.to_thread(conditions, config, application.get("conditions", {}), base_dir)
    apply_gpu_count(config)
    evidence["quality"] = await asyncio.to_thread(quality, application.get("quality", {}), config, base_dir)
    service = (ServicePreparation(application["preparation"], config["pipeline"]["executor"],
               observe_prefix_cache=prefix_cache is None, base_dir=base_dir,
               seed=config.get("seed", 0)) if "preparation" in application else None)
    prepare = None
    if service is not None or prefix_cache is not None or "quality" in application or evidence["quality"]["status"] == "not_applicable":
        prepare = ApplicationPreparation(service, evidence["quality"], prefix_cache)
    token = cancellation or CancellationToken()
    loop = asyncio.get_running_loop()
    previous = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        if sys.platform == "win32":
            previous[sig] = signal.signal(
                sig, lambda *_: loop.call_soon_threadsafe(token.cancel, "user_cancelled"))
        else:
            loop.add_signal_handler(sig, token.cancel, "user_cancelled")
    try:
        return await Coordinator().execute(config, base_dir=base_dir, cancellation=token, evidence=evidence,
                                           preparation=prepare, live_display=live_display, run_id=run_id)
    finally:
        if prepare is not None:
            prepare.close()
        for sig in (signal.SIGINT, signal.SIGTERM):
            if sys.platform == "win32":
                signal.signal(sig, previous[sig])
            else:
                loop.remove_signal_handler(sig)


def _cleanup_results(result_root):
    from perf_benchmark.app.task_records import valid_task_id
    from perf_benchmark.app.task_retention import cleanup_tasks
    from perf_benchmark.plugins.saver.sqlite.archive import cleanup

    def managed_tree(path):
        return path.name == ".trash" or (path.parent.name == "runs" and valid_task_id(path.name))

    root = result_root.resolve(strict=True)
    if any(managed_tree(parent) for parent in (root, *root.parents)):
        raise ValueError("pass the workbench results root to clean up a managed task")
    outcomes = cleanup_tasks(root)
    for current, directories, _files in os.walk(root):
        folder = Path(current)
        descend = []
        for name in sorted(directories):
            path = folder / name
            if path.is_symlink() or managed_tree(path):
                continue
            if path.suffix != ".archive":
                descend.append(name)
                continue
            try:
                outcomes.append(cleanup(path))
            except (OSError, ValueError) as exc:
                outcomes.append({"archive": str(path), "state": "protected", "error": type(exc).__name__})
        directories[:] = descend
    return outcomes


def console_main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "run":
            return run_async(run_config(args.config, args.output_database, tui=args.tui,
                                        prometheus_url=args.prometheus_url, goodput=args.goodput,
                                        task_id=args.task_id, task_name=args.task_name))
        if args.command == "fast-run":
            from perf_benchmark.app.fast_run import run_fast_config
            return run_async(run_fast_config(
                args.config,
                output_dir=args.output_dir,
                goodput=args.goodput,
                concurrency=args.concurrency,
                duration=args.duration,
                sessions=args.sessions,
                rate=args.rate,
                url=args.url,
                model=args.model,
                headers=args.header,
                record_itl=not args.no_itl,
            ))
        if args.command == "tui":
            from perf_benchmark.app.tui import run
            return run_async(run(args.url))
        if args.command == "experiment":
            from perf_benchmark.app.experiments import execute
            print(run_async(execute(args.config)))
            return 0
        if args.command == "compare":
            from perf_benchmark.app.experiments import compare_files, comparison_html
            spec = yaml.safe_load(args.config.read_text())
            result = compare_files(args.baseline, args.candidate, spec)
            comparison_html(result, args.output)
            print(args.output)
            return 0
        if args.command == "report":
            from perf_benchmark.app.report import generate

            result = run_async(generate(args.database, args.output, args.grafana_url))
            print(result.outputs[0].location)
            return 0
        if args.command == "observe":
            from perf_benchmark.app.observe import main

            return main([str(args.database), *(["--config", str(args.config)] if args.config else [])])
        if args.command == "results":
            if args.results_command != "serve":
                from perf_benchmark.plugins.saver.sqlite.archive import seal
                from perf_benchmark.plugins.saver.sqlite.parquet_reader import analyze
                if args.results_command == "archive":
                    print(seal(args.database))
                elif args.results_command == "analyze":
                    print(json.dumps(analyze(args.archives, args.sql, details=args.details), ensure_ascii=False))
                else:
                    print(json.dumps(_cleanup_results(args.root), ensure_ascii=False))
                return 0
            from perf_benchmark.app.results import serve

            serve(args.root, args.host, args.port, config_root=args.config_root,
                  prometheus_url=args.prometheus_url, tempo_url=args.tempo_url, grafana_url=args.grafana_url,
                  grafana_health_url=args.grafana_health_url)
            return 0
        if args.command == "dataset":
            if args.dataset_command == "inspect":
                from perf_benchmark.corpus.inspect import inspect
                result = run_async(inspect(args.config))
                print(yaml.safe_dump(result, allow_unicode=True, sort_keys=True))
                return 0
            from perf_benchmark.corpus.service import execute

            result = run_async(execute(args.dataset_command, args.config, getattr(args, "output", None)))
            print(yaml.safe_dump(result, allow_unicode=True, sort_keys=True))
            return 0
    except (OSError, TypeError, ValueError, PipelineError, yaml.YAMLError) as exc:
        if args.command == "run" and args.task_id:
            from .redaction import DIAGNOSTIC_EXCEPTION_TYPES, diagnostic_cause
            kind = "YAMLError" if isinstance(exc, yaml.YAMLError) else type(exc).__name__
            kind = kind if kind in DIAGNOSTIC_EXCEPTION_TYPES else "Exception"
            print(f"{kind}: {diagnostic_cause(kind, str(exc)) or '[message omitted]'}", file=sys.stderr)
        else:
            print(f"perf-benchmark: {exc}", file=sys.stderr)
        return 2
    return 2
