"""MySQL Result Sink Delivery Plugin."""

from perf_benchmark.config.models import MySqlResultSinkPluginConfig
from perf_benchmark.plugins.delivery.common import DeliveryPluginFactory, delivery_descriptor
from perf_benchmark.results.post_run import _build_mysql_sink


class MySqlResultSinkFactory(DeliveryPluginFactory):
    pass


class MySqlResultSinkConfig(MySqlResultSinkPluginConfig):
    pass


DESCRIPTOR = delivery_descriptor(
    "builtin/mysql-result-sink",
    MySqlResultSinkConfig,
    "result-sink",
    MySqlResultSinkFactory(builder=_build_mysql_sink),
    __name__,
)


def register(catalog) -> None:
    catalog.register(DESCRIPTOR)
