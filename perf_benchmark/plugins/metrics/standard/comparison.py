"""Cross-Run comparison of persisted formal metrics and declared experimental controls."""
import math
from perf_benchmark.core.profiles import GENERATION_KEYS


_SENT_ISOLATION = {
    "salt_sent_backend_unverified": "salt",
    "first_turn_prefix_sent_backend_unverified": "first_turn_prefix",
}
_ATTEMPTED_ISOLATION = {
    **_SENT_ISOLATION,
    "salt_attempted_backend_unverified": "salt",
    "first_turn_prefix_attempted_backend_unverified": "first_turn_prefix",
}
_CACHE_WARMUP_POLICY_FIELDS = (
    "source", "status", "selected_sessions", "planned_requests",
    "attempted_requests", "succeeded_requests", "prefix_tokens", "max_output_tokens", "target_scope",
    "input_count", "output_policy", "routing_mode", "repeats", "concurrency", "request_limit", "dispatch_order",
    "routing_fingerprint",
)


def _send_if_unset(entry):
    """Treat a missing key the same as ``tool_content=send``.

    Results written before this option have no key. ``send`` is that default,
    so the two stay in one comparison group. ``text`` stays a real difference.
    """
    if entry.get("value") == "send" or (entry.get("status") == "unknown" and entry.get("value") is None):
        return {"status": "observed", "value": "send"}
    return entry


def _cache_warmup_policy(warmups):
    policies = [
        {"status": "disabled"} if warmup is None else {
            **{key: warmup.get(key) for key in _CACHE_WARMUP_POLICY_FIELDS},
            "destinations": [{key: destination.get(key) for key in ("name", "replica", "planned_requests")}
                             for destination in warmup.get("destinations", ())],
        }
        for warmup in warmups
    ]
    observed = (bool(policies) and policies[0]["status"] in {"completed", "disabled"}
                and all(policy == policies[0] for policy in policies))
    return {"status": "observed" if observed else "unknown", "value": policies}


def comparison_conditions(evidence, trials, trial_id=None):
    """The condition catalog and values used by formal comparison."""
    side = dict(evidence.get("conditions", {}))
    if not side:
        side["run_conditions"] = {"status": "unknown", "value": None}
    side.setdefault("source_identity", {"status": "unknown", "value": None})
    selected_group = [t for t in trials if t["trial_id"] == trial_id] if trial_id else trials
    preparations = [t.get("metadata", {}).get("preparation") or {} for t in selected_group]
    cache_warmups = [preparation.get("cache_warmup") for preparation in preparations]
    side["cache_warmup_policy"] = _cache_warmup_policy(cache_warmups)
    cache_states = [preparation.get("cache_state") for preparation in preparations]
    if any(state in _ATTEMPTED_ISOLATION for state in cache_states):
        side["cache_isolation"] = {
            "status": "observed" if all(state in _SENT_ISOLATION for state in cache_states) else "unknown",
            "value": sorted({_ATTEMPTED_ISOLATION[state] for state in cache_states if state in _ATTEMPTED_ISOLATION}),
        }
    if any(state in _ATTEMPTED_ISOLATION for state in cache_states) or any(warmup is not None for warmup in cache_warmups):
        side["backend_cache_isolation"] = {"status": "unknown", "value": None}
    overrides = [t["parameters"].get("request_parameters", {}) for t in selected_group]
    side["effective_generation"] = {"status": "observed" if all(not set(row)-GENERATION_KEYS for row in overrides) else "unknown",
        "value": [{k: v for k, v in row.items() if k in GENERATION_KEYS} for row in overrides]}
    side["effective_load"] = {"status": "observed", "value": [
        t.get("load_profile") for t in selected_group]}
    return side


def compare(baseline, candidate, specification):
    if set(specification) - {"allowed_changes", "metrics", "baseline_trial", "candidate_trial"}:
        raise ValueError("unknown comparison setting")
    allowed = specification.get("allowed_changes", [])
    if not isinstance(allowed, list) or any(not isinstance(k, str) for k in allowed):
        raise ValueError("allowed_changes must be condition names")
    ids = [reader.run_ids() for reader in (baseline, candidate)]
    if any(len(items) != 1 for items in ids):
        raise ValueError("comparison requires one Run per SQLite")
    run_ids = [items[0] for items in ids]
    evidence = [reader.measurements(run_id, scope="run", scope_id=run_id).get("evidence", {})
                for reader, run_id in zip((baseline, candidate), run_ids)]
    trials = [reader.trials(run_id) for reader, run_id in zip((baseline, candidate), run_ids)]
    selected = [specification.get(name) for name in ("baseline_trial", "candidate_trial")]
    conditions = [comparison_conditions(value, group, trial_id)
                  for value, group, trial_id in zip(evidence, trials, selected)]
    keys = sorted(set(conditions[0]) | set(conditions[1]))
    if set(allowed) - set(keys):
        raise ValueError("allowed_changes contains an unknown condition")
    rows, comparable = [], bool(keys)
    for key in keys:
        a, b = (side.get(key, {"status": "unknown", "value": None}) for side in conditions)
        if key == "tool_content":
            a, b = _send_if_unset(a), _send_if_unset(b)
        unknown = "unknown" in (a["status"], b["status"]) or (key.endswith("unverified_fields") and (a["value"] or b["value"]))
        changed = a["value"] != b["value"]
        accepted = key in allowed
        if unknown or (changed and not accepted):
            comparable = False
        rows.append({"condition": key, "baseline": a, "candidate": b, "changed": changed,
                     "allowed_change": accepted, "verified": not bool(unknown)})
    qualified = []
    repetition_evidence = []
    for group, trial_id in zip(trials, selected):
        group = [t for t in group if t["trial_id"] == trial_id] if trial_id else list(group)
        valid = [t for t in group if (t.get("validity") or {}).get("execution_status") == "succeeded"
                 and (t.get("validity") or {}).get("status") == "pass"]
        qualified.append(bool(group) and len(valid) == len(group))
        repetition_evidence.append({"selected": len(group), "valid": len(valid),
            "invalid": len(group) - len(valid),
            "declared_expected": sorted({t["repetition"]["expected"] for t in group if t.get("repetition")})})
    metric_rows = []
    metrics = specification.get("metrics")
    if not isinstance(metrics, list) or not metrics:
        raise ValueError("comparison requires selected metrics")
    for rule in metrics:
        if not isinstance(rule, dict) or set(rule) - {"metric", "statistic", "window", "direction", "max_regression_ratio"}:
            raise ValueError("invalid comparison metric rule")
        name, statistic, window = rule["metric"], rule.get("statistic", "p99"), rule.get("window", "overall")
        direction, threshold = rule.get("direction", "lower"), rule.get("max_regression_ratio")
        if direction not in {"higher", "lower"} or (threshold is not None and
            (isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold) or threshold < 0)):
            raise ValueError("invalid regression direction or threshold")
        records = [reader.metric_points(run_id, scope="trial" if trial_id else "run", scope_id=trial_id or run_id,
                                       window=window, names=[name]).get(name)
                   for reader, run_id, trial_id in zip((baseline, candidate), run_ids, selected)]
        values = [record.get("statistics", {}).get(statistic) if record and record.get("availability") == "available" else None for record in records]
        reason = None
        if any(v is None for v in values):
            reason = "metric_unavailable"
        elif records[0].get("formula_version") != records[1].get("formula_version"):
            reason = "formula_version_mismatch"
        elif records[0]["unit"] != records[1]["unit"]:
            reason = "unit_mismatch"
        a, b = values
        delta = b - a if reason is None and a is not None and b is not None else None
        ratio = delta / abs(a) if delta is not None and a is not None and a != 0 else None
        decision = "difference_only"
        if threshold is not None:
            if reason or ratio is None or not comparable or not all(qualified):
                decision = "indeterminate"
            else:
                decision = "regression" if ratio * (1 if direction == "lower" else -1) > threshold else "within_threshold"
        metric_rows.append({"metric": name, "statistic": statistic, "window": window,
                            "baseline": values[0], "candidate": values[1], "delta": delta, "relative_delta": ratio,
                            "unit": records[0]["unit"] if records[0] else None, "decision": decision,
                            "reason": reason, "max_regression_ratio": threshold})
    source_verified = all(side.get("source_identity", {}).get("status") == "observed" for side in conditions)
    return {"baseline_run": run_ids[0], "candidate_run": run_ids[1], "directly_comparable": comparable,
            "load_qualified": qualified, "repetitions": repetition_evidence,
            "conditions": rows, "metrics": metric_rows,
            "quality": [{"association": value.get("quality", {"status": "unverified"}),
                         "effective_trial_statuses": [(t.get("metadata", {}).get("preparation") or {}).get("quality_status", "unverified")
                                                      for t in group]} for value, group in zip(evidence, trials)],
            "source_content": "已核实固定来源身份" if source_verified else "原始数据内容一致性未验证"}
