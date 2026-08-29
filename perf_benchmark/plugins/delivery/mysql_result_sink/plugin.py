"""MySQL Result Sink Delivery Plugin."""

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.delivery.contract import DeliveryPlugin
from perf_benchmark.plugins.delivery.mysql_result_sink.sink import (
    MySqlConnectionConfig,
    MySqlResultSink,
)


def build_mysql_sink(config):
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


class MySqlResultSinkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    connect_timeout_s: float = Field(default=5.0, gt=0)


class MySqlResultSinkPlugin(DeliveryPlugin):
    plugin = "mysql-result-sink"
    config_schema = MySqlResultSinkConfig
    provides = ("result-sink",)
    builder = staticmethod(build_mysql_sink)


PLUGIN = MySqlResultSinkPlugin()
DESCRIPTOR = PLUGIN.descriptor()
MySqlResultSinkFactory = MySqlResultSinkPlugin


def register(catalog) -> None:
    PLUGIN.register(catalog)


__all__ = [
    "DESCRIPTOR",
    "MySqlConnectionConfig",
    "MySqlResultSink",
    "MySqlResultSinkConfig",
    "MySqlResultSinkFactory",
    "MySqlResultSinkPlugin",
    "PLUGIN",
    "build_mysql_sink",
    "register",
]
