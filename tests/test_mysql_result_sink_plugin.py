"""mysql-result-sink Plugin owns MySqlResultSink (TDD seam)."""

from __future__ import annotations

import inspect


def test_mysql_result_sink_lives_in_delivery_plugin_package() -> None:
    from perf_benchmark.plugins.delivery.mysql_result_sink import sink

    module = inspect.getmodule(sink.MySqlResultSink)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.delivery.mysql_result_sink"
    ), "mysql-result-sink Plugin must own MySqlResultSink"


def test_mysql_connection_config_lives_with_sink() -> None:
    from perf_benchmark.plugins.delivery.mysql_result_sink import sink

    module = inspect.getmodule(sink.MySqlConnectionConfig)
    assert module is not None
    assert module.__name__.startswith(
        "perf_benchmark.plugins.delivery.mysql_result_sink"
    )


def test_chassis_reexports_mysql_result_sink() -> None:
    from perf_benchmark.plugins.delivery.mysql_result_sink.sink import MySqlResultSink
    from perf_benchmark.results import mysql as chassis_mysql

    assert chassis_mysql.MySqlResultSink is MySqlResultSink
