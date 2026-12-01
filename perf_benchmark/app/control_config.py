"""Read-only launch preview: a fixed allowlist, never raw configuration."""

import math

import yaml

from .redaction import contains_secret


_CACHE_WARMUP_FIELDS = {"first_turns": ("sessions",), "token_prefix": ("tokens", "max_requests", "sessions"),
                       "dataset": ("sessions", "max_tokens")}


def _display_number(value):
    return ((type(value) is int and abs(value) < 2**53)
            or (type(value) is float and math.isfinite(value)))


def config_summary(path):
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ValueError("cannot read config summary") from None
    return {"items": summary_items(raw)}


def summary_items(raw, *, fixed_only=False):
    try:
        if not isinstance(raw, dict) or not isinstance(raw.get("pipeline"), dict):
            raise ValueError
        pipeline = raw["pipeline"]
        bindings = {stage: pipeline.get(stage, {}) for stage in ("loader", "normalization", "executor", "scheduler")}
        if any(not isinstance(binding, dict) or not isinstance(binding.get("settings", {}), dict)
               for binding in bindings.values()):
            raise ValueError
        executor, loader, scheduler = (bindings[stage].get("settings", {}) for stage in ("executor", "loader", "scheduler"))
        stop, load, sweep = (scheduler.get(key, {}) for key in ("stop", "load", "sweep"))
        if any(not isinstance(value, dict) for value in (stop, load, sweep)):
            raise ValueError
    except ValueError:
        # Parser errors may quote credentials or arbitrary YAML source lines.
        raise ValueError("cannot read config summary") from None

    fields = []

    def add(name, value):
        if name in {"session_count", "max_active_sessions"} and isinstance(value, list):
            value = ", ".join(map(str, value)) if value and all(
                type(n) is int and 0 < n < 2**53 for n in value) else None
        if isinstance(value, str):
            value = value if (value.strip() and len(value) <= 200 and not contains_secret(value)
                              and "://" not in value and "<|" not in value) else None
        elif not _display_number(value):
            value = None
        if value is not None or not fixed_only:
            fields.append({"field": name, "value": value})

    add("model", executor.get("model"))
    add("protocol", bindings["executor"].get("plugin"))
    add("dataset", loader.get("dataset"))
    add("split", loader.get("split"))
    add("normalization", bindings["normalization"].get("plugin"))
    add("scheduler", bindings["scheduler"].get("plugin"))
    for key in ("max_concurrency", "max_active_sessions", "request_rate", "session_rate"):
        if key in scheduler:
            add(key, scheduler[key])
    for key in ("session_count", "duration_s"):
        if key in stop:
            add(key, stop[key])
    for key in ("ramp_up_s", "hold_s"):
        if key in load:
            add(key, load[key])
    if sweep:
        add("sweep_axis", sweep.get("axis"))
        values = sweep.get("values")
        if isinstance(values, list):
            numeric = all(_display_number(value) for value in values)
            add("sweep_values", ", ".join(map(str, values)) if numeric else None)
    application = raw.get("application")
    generation = raw.get("generate_dataset")
    if isinstance(generation, dict):
        for key in ("input", "output_tokens", "shared_prefix_tokens", "prefix_groups", "sessions"):
            value = generation.get(key)
            if type(value) is int and 0 < value < 2**53:
                add(f"generated_{key}", value)
    preparation = application.get("preparation") if isinstance(application, dict) else None
    cache_warmup = preparation.get("cache_warmup") if isinstance(preparation, dict) else None
    source = cache_warmup.get("source") if isinstance(cache_warmup, dict) else None
    if isinstance(source, str) and source in _CACHE_WARMUP_FIELDS:
        add("cache_warmup_source", source)
        for key in _CACHE_WARMUP_FIELDS[source]:
            value = cache_warmup.get(key)
            if type(value) is int and abs(value) < 2**53:
                add(f"cache_warmup_{key}", value)
        for key in ("repeats", "concurrency", "request_limit"):
            value = cache_warmup.get(key)
            if type(value) is int and abs(value) < 2**53:
                add(f"cache_warmup_{key}", value)
    return fields
