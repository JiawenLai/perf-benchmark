"""MySQL Result Sink Delivery Plugin."""

from pydantic import BaseModel, ConfigDict, Field

from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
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


class MySqlResultSinkFactory(DeliveryPluginFactory):
    pass


class MySqlResultSinkConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    connect_timeout_s: float = Field(default=5.0, gt=0)


DESCRIPTOR = delivery_descriptor(
    "mysql-result-sink",
    MySqlResultSinkConfig,
    "result-sink",
    MySqlResultSinkFactory(builder=build_mysql_sink),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)


__all__ = [
    "DESCRIPTOR",
    "MySqlConnectionConfig",
    "MySqlResultSink",
    "MySqlResultSinkConfig",
    "MySqlResultSinkFactory",
    "build_mysql_sink",
    "register",
]
