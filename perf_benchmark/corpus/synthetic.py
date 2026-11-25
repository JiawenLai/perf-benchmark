"""AISBench-style single-turn synthesis with explicit pre-template length units."""

from decimal import Decimal, InvalidOperation
from functools import lru_cache, partial
import math
import random

import numpy as np
import pyarrow as pa

from perf_benchmark.core.validation import random_seed

from .common import RowsWriter, fingerprint, positive, write_yaml
from .generation import DATASET_SCHEMA, dataset_row

# Completions snapshot: raw token ids, not chat text. Old text packages keep DATASET_SCHEMA.
_TOKENIZE_PROMPT_SCHEMA = pa.schema([
    ("id", pa.string()),
    ("prompt", pa.list_(pa.int64())),
    ("input_tokens", pa.int64()),
    ("requested_output_tokens", pa.int64()),
])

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


def _ratio_prefix_tokens(size, value):
    error = "shared_prefix_ratio must be a finite number from 0 to 1 or a percentage from 0% to 100%"
    percentage = isinstance(value, str)
    if percentage:
        text = value.strip()
        if not text.endswith("%"):
            raise ValueError(error)
        text = text[:-1]
    elif isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(error)
    else:
        text = str(value)
    try:
        ratio = Decimal(text)
    except InvalidOperation:
        raise ValueError(error) from None
    if not ratio.is_finite() or not 0 <= ratio <= (100 if percentage else 1):
        raise ValueError(error)
    numerator, denominator = ratio.as_integer_ratio()
    if percentage:
        denominator *= 100
    # Floor the decimal value exactly: 100 * 0.29 must resolve to 29, not 28.
    return size * numerator // denominator, numerator / denominator


def _warm_lanes(sessions, groups, dp_size):
    """Count warm requests when each (prefix group, DP rank) cache starts cold.

    Group assignment stays ``session_index % groups``. Within a group, occurrence
    ``k`` is cold for ``k < dp_size`` (round-robin across independent ranks). One rank
    reproduces ``sessions - groups``.
    """
    warm = 0
    for group in range(groups):
        count = (sessions - group - 1) // groups + 1
        warm += max(0, count - dp_size)
    return warm


def _prefix_on_grid(continuous, size, block_size):
    """Snap a real PrefixLen to an integer, or to a multiple of ``block_size``.

    Halfway cases follow Python ``round`` (ties to even). ``block_size`` counts only
    complete serving blocks; a partial trailing block is not a cache hit.
    """
    if block_size is None:
        return min(size, max(0, int(round(continuous))))
    limit = (size // block_size) * block_size
    return min(limit, max(0, int(round(continuous / block_size)) * block_size))


def sequential_prefix_plan(sessions, size, groups, *, shared_prefix_tokens=None, target_hit_rate=None,
                           block_size=None, dp_size=None):
    """Map PrefixLen or a target rate onto one sequential sampled-id hit fraction.

    The fraction is ``warm * prefix / (sessions * size)``. With the default one cache
    per prefix group, the first request in the group is cold and ``warm`` is
    ``sessions - groups``. ``block_size`` restricts PrefixLen to complete blocks.
    ``dp_size`` counts one cold request per rank inside each group. The result is a
    generation control, not a measured service KV-cache hit rate.
    """
    if type(groups) is not int or not 1 <= groups <= sessions:
        raise ValueError("prefix_groups must be an integer from 1 to sessions")
    if shared_prefix_tokens is not None and target_hit_rate is not None:
        raise ValueError("shared_prefix_tokens and target_prefix_hit_rate cannot both be set")
    if block_size is None and dp_size is None:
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
    if block_size is not None:
        block_size = _length(block_size, "block_size")
    ranks = 1 if dp_size is None else _length(dp_size, "dp_size")
    warm = _warm_lanes(sessions, groups, ranks)
    max_prefix = size if block_size is None else (size // block_size) * block_size
    query_tokens = sessions * size
    maximum = (warm * max_prefix) / query_tokens
    if target_hit_rate is not None:
        requested = _unit_rate(target_hit_rate)
        if requested > maximum and not math.isclose(requested, maximum, rel_tol=0, abs_tol=1e-12):
            detail = f"{maximum} for {sessions} sessions and {groups} prefix groups"
            if block_size is not None:
                detail += f", block_size {block_size}"
            if ranks != 1:
                detail += f", dp_size {ranks}"
            raise ValueError(f"target_prefix_hit_rate exceeds the sequential maximum {detail}")
        requested = min(requested, maximum)
        prefix = 0 if warm == 0 or requested == 0 else _prefix_on_grid(
            requested * sessions * size / warm, size, block_size)
    else:
        requested = None
        prefix = 0 if shared_prefix_tokens is None else shared_prefix_tokens
        if type(prefix) is not int or not 0 <= prefix <= size:
            raise ValueError("shared_prefix_tokens must be an integer between 0 and input")
        if block_size is not None and prefix % block_size:
            raise ValueError("shared_prefix_tokens must be a multiple of block_size")
    hit_tokens = warm * prefix
    rate = hit_tokens / query_tokens
    plan = {
        "shared_prefix_tokens": prefix,
        "prefix_groups": groups,
        "requested_target_hit_rate": requested,
        "effective_target_hit_rate": None if requested is None else rate,
        "theoretical_prefix_hit_tokens": hit_tokens,
        "theoretical_prefix_query_tokens": query_tokens,
        "theoretical_prefix_hit_rate": rate,
        "reachable_prefix_hit_rate_min": 0.0,
        "reachable_prefix_hit_rate_max": maximum,
        "dp_size": ranks,
    }
    if block_size is not None:
        plan["block_size"] = block_size
    return plan


def tokenid_prefix_plan(recipe):
    """Validate the prefix geometry before allocating or sampling any token IDs."""
    size = _length(recipe.get("input"), "input")
    count = _length(recipe.get("sessions"), "sessions")
    shared = recipe.get("shared_prefix_tokens")
    ratio = None
    if "shared_prefix_ratio" in recipe:
        if {"shared_prefix_tokens", "target_prefix_hit_rate"} & recipe.keys():
            raise ValueError("configure only one prefix strategy")
        shared, ratio = _ratio_prefix_tokens(size, recipe["shared_prefix_ratio"])
    plan = sequential_prefix_plan(count, size, recipe.get("prefix_groups", 1), shared_prefix_tokens=shared,
                                  target_hit_rate=recipe.get("target_prefix_hit_rate"), block_size=recipe.get("block_size"),
                                  dp_size=recipe.get("dp_size"))
    if ratio is not None:
        plan["requested_shared_prefix_ratio"] = ratio
    return plan


def generate_synthetic(recipe, tokenizer, directory):
    mode = recipe["mode"]
    tokenize_prompt = recipe.get("tokenize_prompt", False)
    if "tokenize_prompt" in recipe and type(tokenize_prompt) is not bool:
        raise ValueError("tokenize_prompt must be a boolean")
    if tokenize_prompt:
        if mode != "tokenid":
            raise ValueError("tokenize_prompt applies only to mode tokenid")
        # SGLang #40900 token-id generated-shared-prefix is single-turn.
        if recipe.get("multi_turn") is True or "turns" in recipe:
            raise ValueError("tokenize-prompt shared-prefix is single-turn only")
    allowed = {"model", "mode", "sessions", "seed", "output_policy", "input", "output_tokens"}
    if mode == "tokenid":
        allowed.update({
            "shared_prefix_tokens", "shared_prefix_ratio", "prefix_groups", "target_prefix_hit_rate", "block_size", "dp_size",
            "tokenize_prompt",
        })
    if set(recipe) - allowed:
        raise ValueError("unknown or conflicting synthetic recipe fields")
    if "shared_prefix_ratio" in recipe and {"shared_prefix_tokens", "target_prefix_hit_rate"} & set(recipe):
        raise ValueError("configure only one of shared_prefix_tokens, shared_prefix_ratio and target_prefix_hit_rate")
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
    prefix_tokens, prefixes, prefix_ids, prefix_plan = 0, [""], None, None
    if mode == "tokenid":
        prefix_plan = tokenid_prefix_plan(recipe)
        size = recipe["input"]
        prefix_tokens = prefix_plan["shared_prefix_tokens"]
        # Group 0 stays on the request RNG so a single group matches the historical stream.
        sampled = [rng.choices(tokenizer.ordinary, k=prefix_tokens)]
        for group in range(1, prefix_plan["prefix_groups"]):
            group_rng = random.Random(fingerprint([seed, "prefix-group", group]))
            sampled.append(group_rng.choices(tokenizer.ordinary, k=prefix_tokens))
        if tokenize_prompt:
            # Keep the sampled ids. Do not decode, apply a chat template, or re-encode.
            prefix_ids = sampled
        else:
            prefixes = [tokenizer.decode(ids) for ids in sampled]
        input_length = length_sampler(size, lengths_rng)
    else:
        input_length = length_sampler(recipe.get("input"), lengths_rng)
    prefix_counts = None
    if mode == "tokenid" and not tokenize_prompt and size == prefix_tokens:
        prefix_counts = tokenizer.count_chat_batch([[{"role": "user", "content": text}] for text in prefixes])
    @lru_cache(maxsize=128)
    def string_count(size):
        # Retain only integer lengths/counts, never the generated request bodies.
        return tokenizer.count_chat_batch([[{"role": "user", "content": "A " * (size - 1) + "A"}]])[0]

    schema = _TOKENIZE_PROMPT_SCHEMA if tokenize_prompt else DATASET_SCHEMA
    with RowsWriter(directory / "data.parquet", schema) as writer:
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
            if tokenize_prompt:
                exact_prefixes = prefix_ids
                if exact_prefixes is None:
                    raise ValueError("tokenize-prompt prefixes were not sampled")
                for group, suffix, output, length in zip(groups, sequences, outputs, lengths, strict=True):
                    prompt = exact_prefixes[group] + suffix
                    if len(prompt) != length:
                        raise ValueError("tokenize-prompt id length must equal input")
                    if len(prompt) + output > context:
                        raise ValueError("actual input plus output exceeds model context_tokens")
                    writer.append({
                        "id": f"session-{index:08d}", "prompt": prompt,
                        "input_tokens": len(prompt), "requested_output_tokens": output,
                    })
                    index += 1
                continue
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
        "validation": {"exact_input_lengths": bool(tokenize_prompt), "actual_input_lengths_verified": True,
                       "context_limits": True, "tool_history": True, "service_output_lengths": "not_run"},
    }
    if tokenize_prompt:
        result["delivery"] = "tokenize-prompt"
    write_yaml(directory / "manifest.yaml", result)
    return result
