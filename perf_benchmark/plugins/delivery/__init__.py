"""Official Delivery Plugin roster."""

from perf_benchmark.plugin_catalog import IndependentPluginCatalog
from perf_benchmark.plugins.delivery.console_reporter import register as register_console_reporter
from perf_benchmark.plugins.delivery.csv_exporter import register as register_csv_exporter
from perf_benchmark.plugins.delivery.html_exporter import register as register_html_exporter
from perf_benchmark.plugins.delivery.mysql_result_sink import register as register_mysql_result_sink
from perf_benchmark.plugins.delivery.requests_csv_exporter import (
    register as register_requests_csv_exporter,
)
from perf_benchmark.plugins.delivery.xlsx_exporter import register as register_xlsx_exporter


def register(catalog: IndependentPluginCatalog) -> None:
    register_console_reporter(catalog)
    register_html_exporter(catalog)
    register_csv_exporter(catalog)
    register_requests_csv_exporter(catalog)
    register_xlsx_exporter(catalog)
    register_mysql_result_sink(catalog)


__all__ = ["register"]
