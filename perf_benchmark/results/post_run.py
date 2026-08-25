from __future__ import annotations

from perf_benchmark.core.plugins import PluginSpec
from perf_benchmark.plugin_catalog import PluginActivation
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink
from perf_benchmark.results.reporting.console import print_console_report


RESULT_SINKS: dict[str, PluginSpec] = {}
REPORTERS: dict[str, PluginSpec] = {}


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


RESULT_SINKS[MYSQL_POST_PROCESS_KIND] = PluginSpec(
    "result-sink", MYSQL_POST_PROCESS_KIND, "1", _build_mysql_sink
)
REPORTERS["console"] = PluginSpec("reporter", "console", "1", print_console_report)


def result_sink_binding(name: str, config) -> PluginActivation:
    spec = RESULT_SINKS[name]
    return PluginActivation(
        name=name,
        plugin=name,
        version="1",
        scope="execution",
        config={"connect_timeout_s": config.connect_timeout_s},
        criticality="post-run",
        provides=("result-sink",),
        factory=spec.factory,
    )


def configured_reporter_bindings(configured) -> tuple[PluginActivation, ...]:
    return tuple(
        PluginActivation(
            name=item.kind,
            plugin=item.kind,
            version="1",
            scope="execution",
            config=item.model_dump(mode="json", exclude={"kind"}),
            criticality="post-run",
            provides=("reporter",),
            factory=REPORTERS[item.kind].factory,
            order=order,
        )
        for order, item in enumerate(configured)
    )


def configured_result_sink_bindings(configured) -> tuple[PluginActivation, ...]:
    return tuple(result_sink_binding(item.kind, item) for item in configured)
