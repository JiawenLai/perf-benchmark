from pathlib import Path


ROOT = Path(__file__).parents[1]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_unified_scheduling_documentation_matches_the_canonical_trial_contract() -> None:
    scheduling = _read("docs/concepts/scheduling-model.md")
    terminology = _read("docs/concepts/run-trial-session-request.md")
    historical = _read("docs/modes/historical.md")
    index = _read("docs/index.md")
    readme = _read("README.md")
    audit = _read("bluemap/unified_load_engine_acceptance_audit.md")
    architecture = _read("bluemap/unified_load_engine_architecture.md")

    assert "LoadEngine.run_trial(...)" in scheduling
    assert "ResolvedSchedulingPolicy" in scheduling
    assert "TrialInput" in scheduling
    assert all(
        item in scheduling
        for item in (
            "1. 读取一次 monotonic clock",
            "2. 按 dispatch sequence",
            "3. 按 `(due_ns, stable_sequence)`",
            "4. 在 unit/MB 上限内填充 input buffer",
        )
    )
    assert all(
        mode in scheduling
        for mode in (
            "fixed-concurrency",
            "request-rate",
            "historical-replay",
        )
    )

    assert "Logical Request" in terminology
    assert "Attempt" in terminology
    assert "Permit" in terminology
    assert "实际发送到模型服务的一次请求" not in terminology

    assert "历史间隔 / time_scale" in historical
    assert "`2.0` 表示 2 倍速" in historical
    assert "`2.0` 表示放慢到两倍间隔" not in historical

    assert "concepts/scheduling-model.md" in index
    assert "adr/" not in index
    assert ".agents/" not in index
    assert "LoadEngine" in readme
    assert "Workload Scheduler" not in readme
    assert "状态：**已实现" in architecture
    assert "当前实现仍包含彼此独立的 `decide` 和 `drive`" not in architecture

    expected_contract_tests = (
        "test_fixed_concurrency_runs_through_trial_seam_with_ordered_facts",
        "test_request_rate_uses_one_global_absolute_permit_stream",
        "test_historical_replay_scales_one_absolute_schedule_from_first_record",
        "test_fixed_active_sessions_run_serial_turns_with_bounded_replacement",
        "test_session_request_rate_uses_one_global_trial_permit_stream",
        "test_request_rate_completion_precedes_same_tick_permit",
        "test_historical_replay_completion_precedes_same_tick_due_request",
        "test_fixed_active_sessions_complete_before_same_tick_timer_and_input",
        "test_session_request_rate_orders_completion_timer_new_session_and_permit",
        "test_all_workload_modes_persist_the_logical_request_contract",
        "test_trial_seam_contract_persists_summary_events_and_attempts",
        "test_trial_seam_persists_deterministic_session_drain_timeout",
        "test_deferred_state_bound_is_independent_of_workload_size",
        "test_session_timer_task_and_context_high_water_is_independent_of_workload_size",
    )
    assert all(test_name in audit for test_name in expected_contract_tests)
    assert "uv lock --check" in audit
    assert "uv run pytest -q --ignore=tests/e2e" in audit


def test_each_canonical_trial_mode_documents_its_unified_trial_semantics() -> None:
    expected = {
        "closed-loop.md": ("LoadEngine.run_trial(...)", "不会产生 Permit"),
        "open-loop.md": ("LoadEngine.run_trial(...)", "全局 Permit stream"),
        "historical.md": ("LoadEngine.run_trial(...)", "absolute due offset"),
    }

    for filename, phrases in expected.items():
        text = _read(f"docs/modes/{filename}")
        assert all(phrase in text for phrase in phrases), filename

    retired = (
        "fixed-concurrency.md",
        "request-rate.md",
        "historical-replay.md",
        "fixed-active-sessions.md",
        "session-request-rate.md",
    )
    assert all(not (ROOT / "docs/modes" / filename).exists() for filename in retired)


def test_public_configuration_uses_ready_selection_vocabulary() -> None:
    paths = (
        ROOT / "docs/configuration/trials-warmup-quality.md",
        ROOT / "docs/configuration/canonical-examples.md",
    )
    text = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    assert "ready_selection" in text
    assert "ready_dispatch" not in text
