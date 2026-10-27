"""External single-run report.

This plugin does not replace the internal HTML or console exporters and does
not replace the Observation workbench. It writes a redacted Markdown file and
a redacted HTML file from ResultReader summaries.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from perf_benchmark.pipeline.context import ExporterContext
from perf_benchmark.pipeline.contracts.exporter import ExportOutput, ExportResult
from perf_benchmark.pipeline.contracts.results import ResultReader
from perf_benchmark.plugins import register_plugin
from perf_benchmark.plugins.exporter.shareable.report import build_report, render_html, render_markdown


@dataclass(frozen=True, slots=True)
class ShareableSettings:
    output: str


def parse_settings(settings: dict) -> ShareableSettings:
    unknown = sorted(set(settings) - {"output"})
    if unknown:
        raise ValueError(f"unknown shareable exporter settings: {unknown}")
    output = settings.get("output", "shareable-report")
    if not isinstance(output, str) or not output.strip():
        raise ValueError("shareable.output must be a nonempty path")
    return ShareableSettings(output.strip())


@register_plugin(
    stage="exporter",
    name="shareable",
    description="Export a redacted single-run Markdown and HTML report for external sharing",
    settings_parser=parse_settings,
)
class ShareableExporter:
    def __init__(self, settings: object) -> None:
        if not isinstance(settings, ShareableSettings):
            raise TypeError("shareable exporter requires parsed settings")
        self.settings = settings

    async def export(self, run_id: str, results: ResultReader, ctx: ExporterContext) -> ExportResult:
        directory = (ctx.base_dir / Path(self.settings.output).expanduser()).resolve()
        markdown = directory / "report.md"
        html_path = directory / "report.html"
        database = str(Path(results.location).resolve())
        for path in (directory, markdown, html_path):
            if str(path) in {database, database + "-wal", database + "-shm"}:
                raise ValueError("shareable output must not replace the result database")
        await asyncio.to_thread(_write_report, run_id, results, directory, markdown, html_path)
        return ExportResult((
            ExportOutput("shareable-markdown", str(markdown), "markdown"),
            ExportOutput("shareable-html", str(html_path), "html"),
        ))


def _write_report(run_id, results, directory: Path, markdown: Path, html_path: Path) -> None:
    if directory.exists() and not directory.is_dir():
        raise ValueError("shareable.output must be a directory")
    report = build_report(run_id, results)
    documents = ((markdown, render_markdown(report)), (html_path, render_html(report)))
    directory.mkdir(parents=True, exist_ok=True)
    temporary: list[tuple[Path, Path]] = []
    try:
        for path, text in documents:
            with NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=directory,
                prefix=".shareable-",
                suffix=path.suffix,
                delete=False,
            ) as stream:
                stream.write(text)
                temporary.append((Path(stream.name), path))
        for source, path in temporary:
            source.replace(path)
        temporary.clear()
    finally:
        for source, _path in temporary:
            source.unlink(missing_ok=True)


__all__ = ["ShareableExporter", "ShareableSettings", "parse_settings"]
