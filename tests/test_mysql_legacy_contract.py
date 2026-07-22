from __future__ import annotations

from perf_benchmark.results.mysql import MySqlConnectionConfig, MySqlResultSink


class _Cursor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))

    def fetchone(self):
        return None

    def close(self):
        pass


class _Connection:
    def __init__(self):
        self.cursor_instance = _Cursor()
        self.committed = False

    def cursor(self):
        return self.cursor_instance

    def commit(self):
        self.committed = True

    def rollback(self):
        raise AssertionError("rollback was not expected")

    def close(self):
        pass


class _Driver:
    def __init__(self):
        self.connection = _Connection()

    def connect(self, **_kwargs):
        return self.connection


def test_mysql_projection_uses_fixed_legacy_tables_without_ddl() -> None:
    driver = _Driver()
    sink = MySqlResultSink(
        MySqlConnectionConfig("host", 3306, "user", "password", "db"),
        driver_loader=lambda: driver,
    )
    sink.deliver(
        {
            "run": {"run_id": "case-1"},
            "target": {"model": "model-a", "protocol": "openai-chat"},
            "dataset": {"format": "jsonl"},
            "manifest": {"metadata": {}, "effective_config": {}},
            "trials": [
                {
                    "workload_kind": "fixed-concurrency",
                    "workload_config": {"concurrency": 4},
                    "summary": {
                        "total": 2,
                        "succeeded": 2,
                        "mean_input_tokens": 10,
                        "mean_output_tokens": 5,
                        "request_throughput": 1,
                        "output_token_throughput": 5,
                        "ttft": {},
                        "tpot": {},
                        "itl": {},
                        "e2e": {},
                        "decode_throughput": {},
                        "goodput": {"rate": 1, "percentage": 100},
                    },
                }
            ],
        }
    )
    sql = [item[0] for item in driver.connection.cursor_instance.calls]
    assert driver.connection.committed
    assert any("INSERT IGNORE INTO `meta_data`" in item for item in sql)
    assert any("INSERT INTO `metrics_data`" in item for item in sql)
    assert not any(item.lstrip().upper().startswith(("CREATE", "ALTER", "DROP")) for item in sql)
