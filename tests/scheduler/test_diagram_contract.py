from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DIAGRAM_DIR = ROOT / "docs" / "diagrams"
DIAGRAM_SOURCES = (
    "scheduler-queue-topology.json",
    "scheduler-session-turn-attempt.json",
    "scheduler-closed-loop.json",
    "scheduler-open-loop.json",
    "scheduler-stop-exhaustion.json",
)


def _specs() -> list[dict[str, object]]:
    return [json.loads((DIAGRAM_DIR / name).read_text()) for name in DIAGRAM_SOURCES]


def _ids(specs: list[dict[str, object]]) -> set[str]:
    ids: set[str] = set()
    for spec in specs:
        for collection in ("nodes", "flows", "edges"):
            for item in spec.get(collection, []):
                if identifier := item.get("id"):
                    ids.add(identifier)
    return ids


def test_scheduler_diagrams_cover_public_configuration_and_stable_states() -> None:
    specs = _specs()
    text = json.dumps(specs, ensure_ascii=False)
    ids = _ids(specs)

    for token in (
        "single-turn-closed-loop",
        "single-turn-open-loop",
        "multi-turn-closed-loop",
        "multi-turn-open-loop",
        "max_concurrency",
        "max_active_sessions",
        "request_rate",
        "session_rate",
        "max_pending_sessions",
        "max_pending_requests",
        "session_count",
        "duration_s",
        "on_exhausted",
        "arrival_distribution",
        "repetitions",
        "constant",
        "poisson",
        "cycle",
        "error",
        "unbounded_by_scheduler",
    ):
        assert token in text

    assert {
        "session_pending",
        "session_offered_waiting_slot",
        "session_running_waiting_turn",
        "session_terminal_persisted",
        "turn_pending",
        "turn_eligible_rate",
        "turn_prepare_ready",
        "turn_concurrency_running",
        "turn_terminal_persisted",
        "attempt_planned_offered",
        "attempt_preparing_ready",
        "attempt_admitted_inflight",
        "attempt_terminal_persisted",
        "attempt_retry_new",
        "duration_stop",
        "trial_preparing",
        "trial_running",
        "trial_stopping",
        "trial_draining",
        "trial_completed",
        "trial_failed",
        "trial_cancelled",
        "dataset_exhausted",
        "pending_overflow",
        "core_queue_failure",
        "hook_queue_drop",
    } <= ids


def test_scheduler_diagrams_cover_queue_contract_and_label_every_transition() -> None:
    specs = _specs()
    ids = _ids(specs)

    assert {
        "session_pending_queue",
        "attempt_pending_queue",
        "ready_request_queue",
        "inflight_attempts_registry",
        "decoder_chunk_queue",
        "metrics_fact_queue",
        "saver_result_queue",
        "hook_worker_queue",
        "logging_queue",
    } <= ids

    for spec in specs:
        for node in spec.get("nodes", []):
            if not str(node.get("label", "")).startswith("["):
                continue
            contract = str(node.get("sublabel", ""))
            for field in ("E:", "C:", "B:", "P/C:", "F:"):
                assert field in contract, (node["id"], field)

        relationships = [*spec.get("flows", []), *spec.get("edges", [])]
        assert relationships
        for relationship in relationships:
            assert str(relationship.get("label", "")).strip(), relationship.get("id")
