"""Intrusive request-correlated diagnostics; never a formal result producer."""

from time import perf_counter_ns

HEADER = "X-Benchmark-Diagnostic-Id"
LIMIT = 20_000


class RequestCorrelation:
    def __init__(self):
        self.rows = []
        self.dropped = 0
        self.clocks = []

    def install(self, runtime):
        prepare, execute = runtime.prepare_attempt, runtime.execute_attempt

        async def prepared(value):
            result = await prepare(value)
            if any(key.lower() == HEADER.lower() for key in result.spec.headers):
                raise ValueError("diagnostic identity header already present")
            result.spec.headers = {**result.spec.headers, HEADER: f"{value.turn.id}:{value.attempt}"}
            return result

        async def executed(value, signal):
            result = await execute(value, signal)
            if len(self.rows) < LIMIT:
                self.rows.append({
                    "id": value.spec.headers[HEADER], "status": result.status,
                    "client_start_ns": result.request.started_ns,
                    "client_first_content_read_ns": result.request.first_output_ns,
                })
            else:
                self.dropped += 1
            return result

        runtime.prepare_attempt, runtime.execute_attempt = prepared, executed
        return self

    async def check_clock(self, client, url):
        for _ in range(5):
            before = perf_counter_ns()
            async with client.get(url + "/control/correlation-clock") as response:
                response.raise_for_status()
                value = await response.json()
            after = perf_counter_ns()
            at = value["at_ns"]
            self.clocks.append({"before_ns": before, "server_ns": at, "after_ns": after})
            if not before <= at <= after:
                raise ValueError("reference peer does not share the client monotonic clock")

    async def finish(self, client, url, result):
        await self.check_clock(client, url)
        async with client.get(url + "/control/correlation") as response:
            response.raise_for_status()
            server = await response.json()
        report = join(self.rows, server, result.start, result.end, self.dropped, self.clocks)
        derived = sorted(row["ttft_ns"] / 1e6 for row in report["rows"]
                         if row["cohort"] and "ttft_ns" in row)
        if derived != sorted(result.ttft):
            report["errors"].append("formal_ttft_cohort_mismatch")
        return report


def join(client_rows, server, start, end, dropped=0, clocks=()):
    """Keep every join error; select exactly the formal successful start cohort."""
    errors, indexed, rows = [], {}, []
    for row in server["rows"]:
        if row["id"] in indexed:
            errors.append("duplicate_server_identity")
        indexed[row["id"]] = row
    seen = set()
    for client in client_rows:
        identity = client["id"]
        if identity in seen:
            errors.append("duplicate_client_identity")
        seen.add(identity)
        peer = indexed.get(identity)
        if peer is None:
            errors.append("missing_server_identity")
            continue
        row = {**peer, **client}
        row["cohort"] = (client["status"] == "succeeded" and client["client_start_ns"] is not None
                         and start <= client["client_start_ns"] < end)
        if row["cohort"]:
            names = ("client_start_ns", "handler_entered_ns", "header_flush_end_ns",
                     "role_write_begin_ns", "first_write_begin_ns", "client_first_content_read_ns")
            if any(row.get(name) is None or row.get(name) == 0 for name in names):
                errors.append("missing_timing")
            elif any(row[b] < row[a] for a, b in zip(names, names[1:])):
                errors.append("reversed_timing")
            else:
                row["segments_ns"] = {
                    "start_to_handler": row["handler_entered_ns"] - row["client_start_ns"],
                    "handler_to_first_write": row["first_write_begin_ns"] - row["handler_entered_ns"],
                    "first_write_to_client_read": row["client_first_content_read_ns"] - row["first_write_begin_ns"],
                }
                row["ttft_ns"] = row["client_first_content_read_ns"] - row["client_start_ns"]
                row["first_due_lower_ns"] = row["header_flush_end_ns"] + server["first_delay_ns"]
                row["first_due_upper_ns"] = row["role_write_begin_ns"] + server["first_delay_ns"]
                row["server_wakeup_lag_lower_ns"] = row["first_write_begin_ns"] - row["first_due_upper_ns"]
                row["server_wakeup_lag_upper_ns"] = row["first_write_begin_ns"] - row["first_due_lower_ns"]
                assert sum(row["segments_ns"].values()) == row["ttft_ns"]
        rows.append(row)
    if indexed.keys() - seen:
        errors.append("missing_client_identity")
    if dropped or server["dropped"]:
        errors.append("diagnostic_capacity_exceeded")
    return {"scope": "intrusive diagnostics; not qualification; content application-read timestamps",
            "errors": errors, "client_dropped": dropped, "server_dropped": server["dropped"],
            "clock_probes": list(clocks), "rows": rows}
