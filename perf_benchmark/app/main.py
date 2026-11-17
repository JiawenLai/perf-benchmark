from __future__ import annotations

import argparse
import asyncio
import signal
import json
import sys
from pathlib import Path

import yaml
if sys.platform == "win32":
    from asyncio import run as run_async
else:
    from uvloop import run as run_async

from perf_benchmark import __version__
from perf_benchmark.app.config import load_config
from perf_benchmark.core.errors import PipelineError
from perf_benchmark.pipeline.coordinator import Coordinator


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
    serve.add_argument("--grafana-health-url", help="Internal Grafana health URL for dynamic Grafana and Tempo readiness")
    dataset = commands.add_parser("dataset")
    operations = dataset.add_subparsers(dest="dataset_command", required=True)
    for name in ("stats", "generate", "compare", "prepare-trace", "inspect"):
        operation = operations.add_parser(name)
        operation.add_argument("config", type=Path)
        if name not in {"compare", "inspect"}:
            operation.add_argument("--output", type=Path, required=True)
    return root


async def run_config(path: Path, output_database: Path | None = None, *, tui=False,
                     prometheus_url="http://127.0.0.1:9090", goodput=None) -> int:
    config, base_dir = load_config(path)
    apply_goodput_flag(config, goodput)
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
    if output_database is not None:
        config["pipeline"]["saver"] = {"plugin": "sqlite", "settings": {"path": str(output_database.resolve())}}
        for binding in config["pipeline"].get("exporter", {}).get("plugins", []):
            if binding.get("plugin") == "html":
                binding.setdefault("settings", {})["output"] = str(output_database.resolve()) + ".html"
    try:
        if display is not None:
            await display.start()
        run = await execute_config(config, base_dir, live_display=display)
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


async def execute_config(config, base_dir, cancellation=None, live_display=None):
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
                                           preparation=prepare, live_display=live_display)
    finally:
        if prepare is not None:
            prepare.close()
        for sig in (signal.SIGINT, signal.SIGTERM):
            if sys.platform == "win32":
                signal.signal(sig, previous[sig])
            else:
                loop.remove_signal_handler(sig)


def console_main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "run":
            return run_async(run_config(args.config, args.output_database, tui=args.tui,
                                        prometheus_url=args.prometheus_url, goodput=args.goodput))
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
                from perf_benchmark.plugins.saver.sqlite.archive import cleanup, seal
                from perf_benchmark.plugins.saver.sqlite.parquet_reader import analyze
                if args.results_command == "archive":
                    print(seal(args.database))
                elif args.results_command == "analyze":
                    print(json.dumps(analyze(args.archives, args.sql, details=args.details), ensure_ascii=False))
                else:
                    root = args.root.resolve(strict=True)
                    outcomes = []
                    for path in sorted(root.rglob("*.archive")):
                        if not path.is_dir():
                            continue
                        try:
                            outcomes.append(cleanup(path))
                        except (OSError, ValueError) as exc:
                            outcomes.append({"archive": str(path), "state": "protected", "error": type(exc).__name__})
                    print(json.dumps(outcomes, ensure_ascii=False))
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
        print(f"perf-benchmark: {exc}", file=sys.stderr)
        return 2
    return 2
