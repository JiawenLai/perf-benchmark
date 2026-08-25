from __future__ import annotations

from collections.abc import Callable

from perf_benchmark.plugin_catalog import PluginActivation
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.reporting.console import print_console_report


RESULT_SINKS: dict[str, Callable[..., object]] = {}
REPORTERS: dict[str, Callable[..., object]] = {}


def _build_mysql_sink(config):
    return MySqlResultSink(
        MySqlConnectionConfig(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database=config.database,
            connect_timeout_s=config.connect_timeout_s,
        )
    )


RESULT_SINKS[MYSQL_POST_PROCESS_KIND] = _build_mysql_sink
REPORTERS["console"] = print_console_report


def result_sink_binding(name: str, config, definition=None) -> PluginActivation:
    return PluginActivation(
        name=name,
        plugin=name,
        version="1",
        scope="execution",
        config={"connect_timeout_s": config.connect_timeout_s},
        criticality="post-run",
        provides=("result-sink",),
        factory=(definition if definition is not None else RESULT_SINKS[name]),
    )


def configured_reporter_bindings(configured, definitions=None) -> tuple[PluginActivation, ...]:
    return tuple(
        PluginActivation(
            name=item.kind,
            plugin=item.kind,
            version="1",
            scope="execution",
            config=item.model_dump(mode="json", exclude={"kind"}),
            criticality="post-run",
            provides=("reporter",),
            factory=(definitions[order] if definitions is not None else REPORTERS[item.kind]),
            order=order,
        )
        for order, item in enumerate(configured)
    )


def configured_result_sink_bindings(configured, definitions=None) -> tuple[PluginActivation, ...]:
    return tuple(
        result_sink_binding(
            item.kind, item, definitions[order] if definitions is not None else None
        )
        for order, item in enumerate(configured)
    )
