from pathlib import Path

import pytest


def enabled_config(**changes):
    return {"enabled": True, "max_response_bytes": 4096, "memory_bytes": 16384,
            "spool_bytes": 65536, "spool_files": 10, "pending_responses": 4,
            "worker_memory_bytes": 393216, "worker_concurrency": 2,
            "queue_timeout_seconds": 10, "drain_timeout_seconds": 20,
            "judge": {"enabled": False}, **changes}


def parse(value):
    from perf_benchmark.core.response_quality import QualitySettings
    return QualitySettings.parse(value, base_dir=Path("/tmp"))


def test_quality_is_off_without_resources_or_judge_identity():
    settings = parse({})
    assert not settings.enabled
    assert settings.checkers() == ()
    assert settings.safe_summary() == {"enabled": False, "checkers": ()}


def test_enabled_requires_explicit_budgets_and_a_checker():
    with pytest.raises(ValueError, match="explicit"):
        parse({"enabled": True})
    with pytest.raises(ValueError, match="checker"):
        parse(enabled_config(rules={"enabled": False}))
    assert [row["checker_id"] for row in parse(enabled_config()).checkers()] == ["rules"]


@pytest.mark.parametrize("changes", [
    {"enabled": "true"}, {"memory_bytes": 4000}, {"worker_memory_bytes": 16},
    {"spool_bytes": 1}, {"spool_files": 0}, {"worker_concurrency": True},
    {"queue_timeout_seconds": float("inf")}, {"drain_timeout_seconds": 7 * 86400},
    {"spool_directory": ""}, {"unexpected": 1}, {"rules": {"threshold_typo": 1}},
])
def test_invalid_quality_resources_fail_before_admission(changes):
    with pytest.raises((ValueError, TypeError)):
        parse(enabled_config(**changes))


def test_judge_requires_explicit_endpoint_model_and_timeout_without_secrets_in_facts():
    with pytest.raises(ValueError, match="judge"):
        parse(enabled_config(judge={"enabled": True}))
    settings = parse(enabled_config(judge={"enabled": True, "endpoint": "http://localhost:9000/v1/chat/completions",
        "model": "judge-fixture", "api_key_env": "QUALITY_TEST_TOKEN", "timeout_seconds": 2}))
    exported = repr(settings.safe_summary())
    assert "QUALITY_TEST_TOKEN" not in exported and "localhost" not in exported
    assert [row["checker_id"] for row in settings.checkers()] == ["rules", "judge"]
    assert settings.checkers()[1]["judge_model"] == "judge-fixture"
    changed = parse(enabled_config(judge={"enabled": True, "endpoint": "http://localhost:9000/v1/chat/completions",
        "model": "different", "timeout_seconds": 2}))
    assert settings.checkers()[1]["config_fingerprint"] != changed.checkers()[1]["config_fingerprint"]


def test_judge_credentials_in_url_and_unknown_output_settings_rejected():
    for judge in ({"enabled": True, "endpoint": "http://user:secret@host/v1/chat/completions", "model": "m", "timeout_seconds": 2},
                  {"enabled": True, "endpoint": "http://host/v1/chat/completions", "model": "m", "timeout_seconds": 2, "save_output": True}):
        with pytest.raises((TypeError, ValueError)):
            parse(enabled_config(judge=judge))


def test_worker_budget_reserves_json_expansion_for_a_tiny_answer():
    with pytest.raises(ValueError, match='worker_memory_bytes'):
        parse(enabled_config(max_response_bytes=1, worker_memory_bytes=65552))


@pytest.mark.parametrize('value', [0, 1, 'false', 'true', [], {}])
def test_judge_enable_thinking_requires_boolean_or_none(value):
    from perf_benchmark.core.response_quality import QualityJudgeSettings
    with pytest.raises(TypeError, match='enable_thinking'):
        QualityJudgeSettings.parse({'enabled': False, 'enable_thinking': value}, active=False)


def test_judge_thinking_choice_is_frozen_and_changes_only_judge_identity():
    judge = dict(endpoint='http://localhost/judge', model='fixture', timeout_seconds=1)
    configs = [parse(enabled_config(judge=judge | option)) for option in
               ({}, {'enable_thinking': None}, {'enable_thinking': False}, {'enable_thinking': True})]
    assert [config.judge.enable_thinking for config in configs] == [None, None, False, True]
    fingerprints = [config.checkers()[1]['config_fingerprint'] for config in configs]
    assert fingerprints[0] == fingerprints[1]
    assert len(set(fingerprints)) == 3
    assert len({config.checkers()[0]['config_fingerprint'] for config in configs}) == 1
    from dataclasses import FrozenInstanceError
    with pytest.raises(FrozenInstanceError):
        configs[2].judge.enable_thinking = True
