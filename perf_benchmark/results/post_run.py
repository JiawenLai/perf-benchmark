from __future__ import annotations

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.reporting.console import print_console_report


RESULT_SINKS = PluginRegistry("result-sink")
REPORTERS = PluginRegistry("reporter")


def _build_mysql_sink(config):
    return MySqlResultSink(
        MySqlConnectionConfig(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password.get_secret_value(),
            database=config.database,
            connect_timeout_s=config.connect_timeout_s,
        )
    )


RESULT_SINKS.register(MYSQL_POST_PROCESS_KIND, _build_mysql_sink)
REPORTERS.register("console", print_console_report)


def result_sink_binding(name: str, config) -> PluginBinding:
    return RESULT_SINKS.binding(
        name,
        config={
            "host": config.host,
            "port": config.port,
            "user": config.user,
            "database": config.database,
            "connect_timeout_s": config.connect_timeout_s,
        },
        criticality="post-run",
    )


def configured_reporter_bindings(configured) -> tuple[PluginBinding, ...]:
    return tuple(
        REPORTERS.binding(
            item.kind,
            config=item.model_dump(mode="json", exclude={"kind"}),
            order=order,
            criticality="post-run",
        )
        for order, item in enumerate(configured)
    )


def configured_result_sink_bindings(configured) -> tuple[PluginBinding, ...]:
    return tuple(result_sink_binding(item.kind, item) for item in configured)
