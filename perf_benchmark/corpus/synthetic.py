"""AISBench-style single-turn synthesis with explicit pre-template length units."""

from functools import lru_cache, partial
import math
import random

import numpy as np

from perf_benchmark.core.validation import random_seed

from .common import RowsWriter, fingerprint, positive, write_yaml
from .generation import DATASET_SCHEMA, dataset_row

# Bound batch work by rows and sampled tokens (the final row may exceed the token budget).
_BATCH_ROWS = 128
_BATCH_TOKENS = 65536


def _length(value, name):
    positive(value, name)
    if value > 2**20:
        raise ValueError(f"{name} must not exceed 1048576")
    return value


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return value


def length_sampler(value, rng):
    if isinstance(value, int):
        fixed = _length(value, "length")
        return lambda: fixed
    if not isinstance(value, dict):
        raise ValueError("length requires an integer or a distribution object")
    method = value.get("method")
    fields = {"uniform": set(), "gaussian": {"mean", "variance"}, "zipf": {"alpha"},
              "lognormal": {"mean", "sigma"}}
    if method not in fields or set(value) != {"method", "min", "max"} | fields[method]:
        raise ValueError("distribution requires method, min, max and its exact parameters")
    low, high = _length(value["min"], "min"), _length(value["max"], "max")
    if low > high:
        raise ValueError("min must not exceed max")
    if method == "uniform":
        # AISBench samples a continuous uniform value then truncates to int.
        draw = partial(rng.uniform, low, high)
    elif method == "gaussian":
        mean = _number(value["mean"], "mean")
        variance = _number(value["variance"], "variance")
        if variance < 0:
            raise ValueError("variance must be nonnegative")
        draw = partial(rng.normal, mean, math.sqrt(variance))
    elif method == "lognormal":
        mean = _number(value["mean"], "mean")
        sigma = _number(value["sigma"], "sigma")
        if sigma < 0:
            raise ValueError("sigma must be nonnegative")
        draw = partial(rng.lognormal, mean, sigma)
    else:
        alpha = _number(value["alpha"], "alpha")
        if not 1 < alpha <= 10:
            raise ValueError("alpha must be greater than 1 and at most 10")
        draw = partial(rng.zipf, alpha)
    return lambda: int(np.clip(draw(), low, high))


def _unit_rate(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("target_prefix_hit_rate must be a finite number from 0 to 1")
    return float(value)


def sequential_prefix_plan(sessions, size, groups, *, shared_prefix_tokens=None, target_hit_rate=None):
    """Map PrefixLen or a target rate onto one sequential sampled-id hit fraction.

    The fraction is ``(sessions - groups) * prefix / (sessions * size)``: the first
    request in each prefix group is cold, and every later request reuses that group's
    sampled prefix. It is a generation control, not a measured service KV-cache hit rate.
    """
    if type(groups) is not int or not 1 <= groups <= sessions:
        raise ValueError("prefix_groups must be an integer from 1 to sessions")
    if shared_prefix_tokens is not None and target_hit_rate is not None:
        raise ValueError("shared_prefix_tokens and target_prefix_hit_rate cannot both be set")
    warm = sessions - groups
    maximum = warm / sessions
    if target_hit_rate is not None:
        requested = _unit_rate(target_hit_rate)
        if requested > maximum and not math.isclose(requested, maximum, rel_tol=0, abs_tol=1e-12):
            raise ValueError(
                "target_prefix_hit_rate exceeds the sequential maximum "
                f"{maximum} for {sessions} sessions and {groups} prefix groups"
            )
        requested = min(requested, maximum)
        prefix = 0 if warm == 0 or requested == 0 else int(round(requested * sessions * size / warm))
        prefix = min(size, max(0, prefix))
    else:
        requested = None
        prefix = 0 if shared_prefix_tokens is None else shared_prefix_tokens
        if type(prefix) is not int or not 0 <= prefix <= size:
            raise ValueError("shared_prefix_tokens must be an integer between 0 and input")
    hit_tokens = warm * prefix
    query_tokens = sessions * size
    return {
        "shared_prefix_tokens": prefix,
        "prefix_groups": groups,
        "requested_target_hit_rate": requested,
        "theoretical_prefix_hit_tokens": hit_tokens,
        "theoretical_prefix_query_tokens": query_tokens,
        "theoretical_prefix_hit_rate": hit_tokens / query_tokens,
    }


def generate_synthetic(recipe, tokenizer, directory):
    mode = recipe["mode"]
    allowed = {"model", "mode", "sessions", "seed", "output_policy", "input", "output_tokens"}
    if mode == "tokenid":
        allowed.update({"shared_prefix_tokens", "prefix_groups", "target_prefix_hit_rate"})
    if set(recipe) - allowed:
        raise ValueError("unknown or conflicting synthetic recipe fields")
    count = _length(recipe.get("sessions"), "sessions")
    context = positive(recipe["model"].get("context_tokens"), "context_tokens")
    seed = random_seed(recipe.get("seed", 0))
    policy = recipe.get("output_policy", "fixed")
    if policy not in {"fixed", "natural"}:
        raise ValueError("output_policy must be fixed or natural")
    # Hash signed integer seeds into NumPy's nonnegative seed domain.
    lengths_rng = np.random.default_rng(int(fingerprint([seed, "lengths"]), 16))
    output_length = length_sampler(recipe.get("output_tokens"), lengths_rng)
    rng = random.Random(seed)
    prefix_tokens, prefixes, prefix_plan = 0, [""], None
    if mode == "tokenid":
        size = _length(recipe.get("input"), "input")
        prefix_plan = sequential_prefix_plan(
            count, size, recipe.get("prefix_groups", 1),
            shared_prefix_tokens=recipe.get("shared_prefix_tokens"),
            target_hit_rate=recipe.get("target_prefix_hit_rate"),
        )
        prefix_tokens = prefix_plan["shared_prefix_tokens"]
        # Group 0 stays on the request RNG so a single group matches the historical stream.
        prefixes = [tokenizer.decode(rng.choices(tokenizer.ordinary, k=prefix_tokens))]
        for group in range(1, prefix_plan["prefix_groups"]):
            group_rng = random.Random(fingerprint([seed, "prefix-group", group]))
            prefixes.append(tokenizer.decode(group_rng.choices(tokenizer.ordinary, k=prefix_tokens)))
        input_length = length_sampler(size, lengths_rng)
    else:
        input_length = length_sampler(recipe.get("input"), lengths_rng)
    prefix_counts = None
    if mode == "tokenid" and size == prefix_tokens:
        prefix_counts = tokenizer.count_chat_batch([[{"role": "user", "content": text}] for text in prefixes])
    @lru_cache(maxsize=128)
    def string_count(size):
        # Retain only integer lengths/counts, never the generated request bodies.
        return tokenizer.count_chat_batch([[{"role": "user", "content": "A " * (size - 1) + "A"}]])[0]

    with RowsWriter(directory / "data.parquet", DATASET_SCHEMA) as writer:
        index = 0
        while index < count:
            lengths, outputs, sequences, groups = [], [], [], []
            work = 0
            while index + len(lengths) < count and len(lengths) < _BATCH_ROWS and work < _BATCH_TOKENS:
                row = index + len(lengths)
                size, output = input_length(), output_length()
                lengths.append(size)
                outputs.append(output)
                work += size
                if mode == "tokenid":
                    groups.append(row % prefix_plan["prefix_groups"])
                    sequences.append(rng.choices(tokenizer.ordinary, k=size - prefix_tokens))
            if mode == "string":
                texts = ["A " * (size - 1) + "A" for size in lengths]
                actuals = [string_count(size) for size in lengths]
            elif prefix_counts is not None:
                texts = [prefixes[group] for group in groups]
                actuals = [prefix_counts[group] for group in groups]
            else:
                texts = [prefixes[group] + text for group, text in zip(groups, tokenizer.decode_batch(sequences), strict=True)]
                actuals = tokenizer.count_chat_batch([[{"role": "user", "content": text}] for text in texts])
            for text, actual, output in zip(texts, actuals, outputs, strict=True):
                request = {"messages": [{"role": "user", "content": text}]}
                if actual + output > context:
                    raise ValueError("actual input plus output exceeds model context_tokens")
                writer.append(dataset_row(f"session-{index:08d}", 0, request, actual, output, mode, policy, tokenizer))
                index += 1
    result = {
        "version": 1, "mode": mode, "seed": seed, "sessions": count, "turns": count,
        "recipe_fingerprint": fingerprint(recipe), "tokenizer_fingerprint": tokenizer.fingerprint,
        "tokenizer": tokenizer.identity, "context_tokens": context, "output_policy": policy,
        "input_length_unit": "sampled_token_ids" if mode == "tokenid" else "A_repetitions",
        "shared_prefix_tokens": prefix_tokens,
        **({} if prefix_plan is None else prefix_plan),
        "validation": {"exact_input_lengths": False, "actual_input_lengths_verified": True,
                       "context_limits": True, "tool_history": True, "service_output_lengths": "not_run"},
    }
    write_yaml(directory / "manifest.yaml", result)
    return result
