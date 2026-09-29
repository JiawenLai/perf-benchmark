"""Opt-in aggregate call profile and SQLite phase timing, not performance scores.

CPython monitoring can include other threads; never attribute this call profile
to the thread that enabled it. SQL wall times include scheduling/GIL waits.
"""
import cProfile
import pstats
from collections import defaultdict
from time import perf_counter, thread_time


class TimedConnection:
    def __init__(self, connection):
        self.connection = connection
        self.seconds = defaultdict(float)
        self.calls = defaultdict(int)
        self.cpu_seconds = defaultdict(float)

    def __getattr__(self, name):
        return getattr(self.connection, name)

    def execute(self, sql, *args):
        key = sql.split()[0]
        started, cpu = perf_counter(), thread_time()
        try:
            return self.connection.execute(sql, *args)
        finally:
            self.seconds[key] += perf_counter() - started
            self.calls[key] += 1
            self.cpu_seconds[key] += thread_time() - cpu

    def __enter__(self):
        self.connection.__enter__()
        return self

    def __exit__(self, *args):
        started, cpu = perf_counter(), thread_time()
        try:
            return self.connection.__exit__(*args)
        finally:
            self.seconds['transaction_exit'] += perf_counter() - started
            self.calls['transaction_exit'] += 1
            self.cpu_seconds['transaction_exit'] += thread_time() - cpu


def start(runtime):
    from perf_benchmark.plugins.saver import sqlite
    original = sqlite._encode_row
    encoding = dict(calls=0, seconds=0., cpu_seconds=0.)

    def encode(row):
        started, cpu = perf_counter(), thread_time()
        try:
            return original(row)
        finally:
            encoding["calls"] += 1
            encoding["seconds"] += perf_counter() - started
            encoding["cpu_seconds"] += thread_time() - cpu

    connection = TimedConnection(runtime.backend.connection)
    profile = cProfile.Profile()
    profile.enable()
    sqlite._encode_row = encode
    runtime.backend.connection = connection
    return profile, original, encoding


def stop(state, runtime):
    from perf_benchmark.plugins.saver import sqlite
    profile, original, encoding = state
    profile.disable()
    sqlite._encode_row = original
    connection = runtime.backend.connection
    runtime.backend.connection = connection.connection
    entries = pstats.Stats(profile).stats
    result = {'top': [dict(function=f'{key[0]}:{key[1]}:{key[2]}', calls=value[1],
                          self_seconds=value[2], cumulative_seconds=value[3])
                      for key, value in sorted(entries.items(), key=lambda entry: entry[1][2], reverse=True)[:25]]}
    result.update(encoding=encoding, sql_seconds=dict(connection.seconds), sql_cpu_seconds=dict(connection.cpu_seconds),
                  sql_calls=dict(connection.calls),
                  profile_scope="aggregate calls; no per-thread attribution")
    return result
