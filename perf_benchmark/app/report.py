"""Offline application entrypoint; uses the same Exporter as the pipeline."""

import asyncio
from pathlib import Path

from perf_benchmark.pipeline.context import ExporterContext
from perf_benchmark.pipeline.contracts import ExportResult
from perf_benchmark.plugins.exporter.html import HtmlExporter, parse_settings
from perf_benchmark.plugins.saver.sqlite import SQLiteSaver
from perf_benchmark.plugins.saver.sqlite.archive import reader_lease
from perf_benchmark.runtime.cancellation import CancellationToken


async def generate(database: Path, output: Path, grafana_url: str = '') -> ExportResult:
    def write_report():
        # The worker owns its lease even if the caller is cancelled mid-render.
        with reader_lease(database):
            reader = SQLiteSaver.open_reader(str(database))
            run_ids = reader.run_ids()
            if len(run_ids) != 1:
                raise ValueError('report requires exactly one Run per database')
            exporter = HtmlExporter(parse_settings({'output': str(output), 'grafana_url': grafana_url}))
            return asyncio.run(exporter.export(run_ids[0], reader, ExporterContext(Path.cwd(), CancellationToken())))

    return await asyncio.to_thread(write_report)
