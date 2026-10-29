"""Missing cached_tokens stay indeterminate. Soft-OK re-verify does not invent zeros."""

from pathlib import Path

import pytest

from benchmarks.real_serving_validation_2026_10_28.cache_validation import (
    cache_values,
    interpret,
    observed_cached_token,
    reverify_cache_effect,
)

ROOT = Path("benchmarks/real_serving_validation_2026_10_28")
COMPARISON = ROOT / "comparison_tables_and_open_issues.md"
MISSING = None

# Published per-request cached_tokens. None is the table's "?", never a stored zero.
SGLANG_CHAT = {
    ("cross_cycle", "none"): ([MISSING, 2048, 2048, 2048], [2048, 2048, 2048, 2048]),
    ("cross_cycle", "salt"): ([MISSING, MISSING, MISSING, MISSING], [MISSING, MISSING, MISSING, MISSING]),
    ("cross_cycle", "first_turn_prefix"): ([MISSING, MISSING, MISSING, MISSING], [MISSING, MISSING, MISSING, MISSING]),
    ("same_cycle", "none"): ([MISSING, 2048, 2048, 2048], [2048, 2048, 2048, 2048]),
    ("same_cycle", "salt"): ([MISSING, 2048, 2048, 2048], [MISSING, 2048, 2048, 2048]),
    ("same_cycle", "first_turn_prefix"): ([MISSING, 2112, 2112, 2112], [MISSING, 2112, 2112, 2112]),
}
SGLANG_RESPONSES = {
    ("cross_cycle", "none"): ([0, 2048, 2048, 2048], [2048, 2048, 2048, 2048]),
    ("cross_cycle", "salt"): ([0, 0, 0, 0], [0, 0, 0, 0]),
    ("cross_cycle", "first_turn_prefix"): ([0, 0, 0, 0], [0, 0, 0, 0]),
    ("same_cycle", "none"): ([0, 2048, 2048, 2048], [2048, 2048, 2048, 2048]),
    ("same_cycle", "salt"): ([0, 2048, 2048, 2048], [0, 2048, 2048, 2048]),
    ("same_cycle", "first_turn_prefix"): ([0, 2112, 2112, 2112], [0, 2112, 2112, 2112]),
}
VLLM_CHAT = {
    ("cross_cycle", "none"): ([0, 1584, 1584, 1584], [1584, 1584, 1584, 1584]),
    ("cross_cycle", "salt"): ([0, 0, 0, 0], [0, 0, 0, 0]),
    ("cross_cycle", "first_turn_prefix"): ([0, 0, 0, 0], [0, 0, 0, 0]),
    ("same_cycle", "none"): ([0, 1584, 1584, 1584], [1584, 1584, 1584, 1584]),
    ("same_cycle", "salt"): ([0, 1584, 1584, 1584], [0, 1584, 1584, 1584]),
    ("same_cycle", "first_turn_prefix"): ([0, 2112, 2112, 2112], [0, 2112, 2112, 2112]),
}
COMPLETE = {
    ("cross_cycle", "none"): "baseline_positive",
    ("cross_cycle", "salt"): "isolation_observed",
    ("cross_cycle", "first_turn_prefix"): "reduction_observed",
    ("same_cycle", "none"): "baseline_positive",
    ("same_cycle", "salt"): "shared_scope_reuse_and_trial_boundary_observed",
    ("same_cycle", "first_turn_prefix"): "shared_scope_reuse_and_trial_boundary_observed",
}


def _cases(matrix, transport="passed"):
    return [{
        "scope": scope,
        "mode": mode,
        "transport_status": transport,
        "cache_usage": [
            {"cached_tokens": list(trial), "turn_cached_tokens": list(trial),
             "fully_observed": all(type(value) is int for value in trial)}
            for trial in trials
        ],
    } for (scope, mode), trials in matrix.items()]


def _by_key(assessments):
    return {(item["scope"], item["mode"]): item for item in assessments}


def test_observed_cached_token_keeps_explicit_zero_and_drops_missing():
    assert observed_cached_token(0) == 0
    assert observed_cached_token(2048) == 2048
    for missing in (None, "?", "", False, 0.0, -1, True):
        assert observed_cached_token(missing) is None


def test_cache_values_do_not_zero_fill_missing_or_non_integers():
    facts = {
        "trials": [{"trial_id": "t"}],
        "turns": [
            {"trial_id": "t", "turn_id": turn_id, "ordinal": index, "usage": usage}
            for index, (turn_id, usage) in enumerate((
                ("a", {"prompt_tokens": 2110}),
                ("b", {"cached_tokens": 0}),
                ("c", {"cached_tokens": "?"}),
                ("d", {"cached_tokens": 0.0}),
            ))
        ],
        "attempts": [
            {"turn_id": "a", "usage": {"prompt_tokens": 2110}},
            {"turn_id": "b", "usage": {"cached_tokens": 0}},
            {"turn_id": "c", "usage": {"cached_tokens": "?"}},
            {"turn_id": "d", "usage": {"cached_tokens": 0.0}},
        ],
    }
    row = cache_values(facts)[0]
    assert row["cached_tokens"] == [None, 0, None, None]
    assert row["turn_cached_tokens"] == row["cached_tokens"]
    assert row["fully_observed"] is False
    assert row["cached_tokens"].count(0) == 1


def test_sglang_chat_missing_usage_stays_indeterminate():
    assessed = _by_key(reverify_cache_effect(_cases(SGLANG_CHAT)))
    assert set(assessed) == set(SGLANG_CHAT)
    for key, trials in SGLANG_CHAT.items():
        item = assessed[key]
        assert item["cache_effect_status"] == "indeterminate"
        assert item["reverify"] == "indeterminate"
        assert item["cached_tokens"] == [list(trial) for trial in trials]
        assert any(value is None for row in item["cached_tokens"] for value in row)
        assert 0 not in [value for row in item["cached_tokens"] for value in row]


def test_lying_fully_observed_flag_does_not_treat_missing_as_zero():
    cases = _cases(SGLANG_CHAT)
    for case in cases:
        for row in case["cache_usage"]:
            row["fully_observed"] = True
    assessed = interpret(cases)
    assert {item["cache_effect_status"] for item in assessed} == {"indeterminate"}
    assert all("incomplete" in item["reason"] or "unavailable" in item["reason"] for item in assessed)


def test_complete_usage_soft_ok_reverify_matches_published_controls():
    for matrix in (SGLANG_RESPONSES, VLLM_CHAT):
        assessed = _by_key(reverify_cache_effect(_cases(matrix)))
        assert {key: item["cache_effect_status"] for key, item in assessed.items()} == COMPLETE
        assert {item["reverify"] for item in assessed.values()} == {"soft_ok"}
        for key, trials in matrix.items():
            assert assessed[key]["cached_tokens"] == [list(trial) for trial in trials]


@pytest.mark.parametrize("mode", ["none", "salt"])
@pytest.mark.parametrize("defect", ["missing", "mismatch", "non_integer", "invalid_flag"])
def test_reverify_preserves_incomplete_case_and_baseline_evidence(mode, defect):
    cases = _cases(VLLM_CHAT)
    case = next(case for case in cases if (case["scope"], case["mode"]) == ("cross_cycle", mode))
    row = case["cache_usage"][0]
    if defect == "missing":
        del row["turn_cached_tokens"]
    elif defect == "mismatch":
        row["turn_cached_tokens"][0] += 100
    elif defect == "non_integer":
        row["turn_cached_tokens"][0] = float(row["cached_tokens"][0])
    else:
        row["fully_observed"] = False

    assessed = _by_key(reverify_cache_effect(cases))
    assert assessed["cross_cycle", "salt"]["cache_effect_status"] == "indeterminate"
    assert assessed["cross_cycle", "salt"]["reverify"] == "indeterminate"
    if mode == "none":
        assert assessed["cross_cycle", "none"]["cache_effect_status"] == "indeterminate"
    else:
        assert assessed["cross_cycle", "none"]["cache_effect_status"] == "baseline_positive"
    assert assessed["same_cycle", "salt"]["reverify"] == "soft_ok"


def test_historical_transport_failure_is_not_upgraded_and_blank_usage_stays_missing():
    historical = _by_key(reverify_cache_effect(_cases(VLLM_CHAT, transport="failed")))
    assert {item["cache_effect_status"] for item in historical.values()} == {"indeterminate"}
    assert {item["reverify"] for item in historical.values()} == {"indeterminate"}
    for key, trials in VLLM_CHAT.items():
        assert historical[key]["cached_tokens"] == [list(trial) for trial in trials]

    cases = _cases(VLLM_CHAT)
    salt = next(case for case in cases if (case["scope"], case["mode"]) == ("cross_cycle", "salt"))
    salt["cache_usage"][0]["cached_tokens"][0] = None
    salt["cache_usage"][0]["fully_observed"] = True
    assessed = _by_key(reverify_cache_effect(cases))
    blank = assessed["cross_cycle", "salt"]
    assert blank["cache_effect_status"] == "indeterminate"
    assert blank["reverify"] == "indeterminate"
    assert blank["cached_tokens"][0][0] is None
    assert blank["cached_tokens"][0][1:] == [0, 0, 0]
    assert assessed["cross_cycle", "none"]["cache_effect_status"] == "baseline_positive"
    assert assessed["cross_cycle", "none"]["reverify"] == "soft_ok"
    # A sibling with missing usage does not erase a case whose own usage is complete.
    assert assessed["cross_cycle", "first_turn_prefix"]["cache_effect_status"] == "reduction_observed"
    assert assessed["cross_cycle", "first_turn_prefix"]["reverify"] == "soft_ok"


def test_published_cache_tables_and_input_totals_are_not_rewritten():
    chat = (ROOT / "cache_sglang_results.md").read_text()
    vllm = (ROOT / "cache_vllm_results.md").read_text()
    comparison = COMPARISON.read_text()
    unresolved = comparison.split("### 仍未解决或尚未验收", 1)[1].split("## 原始证据入口", 1)[0]
    assert "[?,2048,2048,2048]" in chat
    assert "绝不是零" in chat
    assert "六个case的缓存效果均为indeterminate" in chat
    assert "[0,1584,1584,1584]" in vllm
    assert "六个cache_effect_status均为indeterminate" in vllm
    assert "缺失值没有补0" in vllm
    assert "| 缓存证据缺口 |" not in unresolved
    assert "Soft-OK 复验正对照与隔离" in comparison
    for number in ("8160", "8529", "8192", "1180", "1212"):
        assert number in comparison
