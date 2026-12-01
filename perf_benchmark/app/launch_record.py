"""Persist the public launch parameters of a registered workbench task."""

import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

import yaml

from .redaction import contains_secret

PUBLIC_LAUNCH_FILE = "public-launch.yaml"


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _threshold(value):
    return _number(value) or (isinstance(value, str) and re.fullmatch(r"\d+(?:\.\d+)?(?:ms|s|%)", value) is not None)


def _numbers(value):
    if isinstance(value, list):
        return all(_number(item) for item in value)
    return _number(value)


def _identifier(value):
    return (isinstance(value, str) and len(value) <= 200 and not contains_secret(value)
            and all(part not in {".", ".."} for part in value.split("/"))
            and re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", value) is not None)


def _fields(*, numbers="", identifiers="", flags=""):
    return {**dict.fromkeys(numbers.split(), _number), **dict.fromkeys(identifiers.split(), _identifier),
            **dict.fromkeys(flags.split(), lambda value: type(value) is bool)}


def _stage(**settings):
    return {"plugin": _identifier, "settings": settings}


_SCHEDULER = {
    **_fields(numbers="max_concurrency request_rate session_rate max_pending_requests max_pending_sessions repetitions",
              identifiers="on_exhausted arrival_distribution"),
    "max_active_sessions": _numbers,
    "stop": {"session_count": _numbers, "duration_s": _number},
    "load": _fields(numbers="ramp_up_s hold_s"),
    "retry": {**_fields(identifiers="model", numbers="probability max_attempts delay_s"), "on_status": [_identifier]},
    "cancel": {**_fields(identifiers="model", numbers="probability"), "after_outputs": _fields(numbers="min max")},
    "sweep": {"axis": _identifier, "values": _numbers, **_fields(numbers="nextn acceptance_rate"),
              "search": _fields(numbers="min max initial resolution max_trials timeout_s"),
              "validity": _fields(numbers="min_duration_s max_scheduler_lag_ms load_tolerance_ratio"),
              "slo": {"window": _identifier, "min_samples": _number,
                      "rules": [{**_fields(identifiers="metric statistic op"), "value": _threshold}]}},
}
_SCHEMA = {
    "seed": _number,
    "dataset_binding": _fields(identifiers="id revision source"),
    "generate_dataset": {
        **_fields(numbers="seed sessions input output_tokens prefix_groups shared_prefix_tokens shared_prefix_ratio "
                          "target_prefix_hit_rate block_size dp_size", identifiers="mode output_policy", flags="tokenize_prompt"),
        "model": _fields(numbers="context_tokens"),
    },
    "application": {
        "conditions": _fields(numbers="gpu_count"),
        "preparation": {**_fields(numbers="warmup_requests timeout_seconds", identifiers="adapter", flags="exclusive"),
                        "cache_warmup": _fields(identifiers="source", numbers="tokens sessions max_tokens max_requests "
                                               "repeats concurrency request_limit")},
    },
    "hooks": {"events": {"trial.before_start": [
        {"hook": lambda name: name == "request-parameters",
         "settings": {"parameters": _fields(numbers="temperature top_p top_k min_p frequency_penalty "
                                            "presence_penalty repetition_penalty seed max_tokens")}},
    ]}},
    "observation": _fields(numbers="sample_rate", identifiers="trace_mode", flags="enabled"),
    "pipeline": {
        "loader": _stage(**_fields(identifiers="dataset split", numbers="batch_rows")),
        "normalization": _stage(**_fields(numbers="output_tokens", flags="multi_turn live_continuation")),
        "selector": _stage(**_fields(numbers="limit")),
        "executor": _stage(**_fields(identifiers="model connection_scope cache_isolation", flags="stream",
                                     numbers="timeout_seconds max_tokens")),
        "scheduler": _stage(**_SCHEDULER),
        "metrics": _stage(),
        "saver": _stage(),
        "exporter": {"plugins": [_stage()]},
    },
}


def _project(value, schema):
    if isinstance(schema, dict):
        if isinstance(value, dict):
            if "hook" in schema and not schema["hook"](value.get("hook")):
                return None
            return {key: kept for key, child in schema.items() if key in value
                    and (kept := _project(value[key], child)) is not None} or None
    elif isinstance(schema, list):
        if isinstance(value, list):
            return [kept for item in value if (kept := _project(item, schema[0])) is not None] or None
    elif schema(value):
        return value
    return None


def save_launch_record(directory, config, registration):
    # The task name already passed the registration check. URLs may contain secrets in paths or queries.
    name = registration["name"]
    public = {"name": name} if "://" not in name and not contains_secret(name) else {}
    public.update(_project({**config, "dataset_binding": registration.get("dataset")}, _SCHEMA) or {})
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            yaml.safe_dump(public, stream, allow_unicode=True, sort_keys=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / PUBLIC_LAUNCH_FILE)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
