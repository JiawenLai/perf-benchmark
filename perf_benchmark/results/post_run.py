from __future__ import annotations

from perf_benchmark.core.plugins import PluginBinding, PluginRegistry
from perf_benchmark.results.models import MYSQL_POST_PROCESS_KIND
from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink


RESULT_SINKS = PluginRegistry("result-sink")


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
