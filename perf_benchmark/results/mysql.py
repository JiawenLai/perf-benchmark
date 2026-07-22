from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Callable, Mapping

from perf_benchmark.mysql_legacy import write_legacy_projection


@dataclass(frozen=True, slots=True)
class MySqlConnectionConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    connect_timeout_s: float = 5.0


class MySqlResultSink:
    """Write canonical summaries into the fixed legacy ``meta_data``/``metrics_data`` tables."""

    def __init__(
        self, config: MySqlConnectionConfig, *, driver_loader: Callable[[], object] | None = None
    ) -> None:
        self.config, self.driver_loader = config, driver_loader or _load_driver

    def deliver(self, payload: Mapping[str, object]) -> None:
        driver = self.driver_loader()
        connection = driver.connect(
            host=self.config.host,
            port=self.config.port,
            user=self.config.user,
            password=self.config.password,
            database=self.config.database,
            connect_timeout=self.config.connect_timeout_s,
            charset="utf8mb4",
            autocommit=False,
        )
        try:
            cursor = connection.cursor()
            try:
                write_legacy_projection(cursor, payload)
                connection.commit()
            finally:
                cursor.close()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def _load_driver():
    return importlib.import_module("pymysql")
