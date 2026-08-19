# 06 — Execute recorded-snapshot and live-text Context modes

**What to build:** Let operators choose an explicit, auditable Context mode: faithful recorded snapshot replay for arbitrary prepared requests, or live continuation for pure text conversations where successful actual assistant output becomes the next Turn's history.

**Blocked by:** 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**Status:** resolved

- [x] Recorded-snapshot mode dispatches every Turn's complete prepared snapshot and never appends an actual response to a later Turn.
- [x] SWE supports recorded-snapshot only, including Sessions whose tools, tool choice, system messages, and controls differ by Turn.
- [x] ShareGPT and LooGLE default to recorded-snapshot and may select live-text-continuation only for pure text user/assistant conversations.
- [x] Live-text-continuation prepares only each new user input and appends successful actual assistant text before the next Turn; recorded answers remain reference facts.
- [x] Structured tool calls, tool results, dynamic system injection, or non-text content make live mode fail during preparation rather than at runtime.
- [x] Retry creates a new Attempt without mutating context; successful empty output appends an empty assistant message exactly once.
- [x] `skip-turn` advances without an assistant entry, while `end-session` and `abort-trial` prevent later Turns according to Session Error Policy.
- [x] Context mode and Turn shape participate in Prepared Workload identity and Scheduling Facts, with behavior tests for success, retry, skip, and terminal failure.

## Answer

Resolved through the frozen Context-mode preparation and unified Session execution path.
Recorded-snapshot now dispatches every prepared `ModelInput` unchanged, including non-chat
snapshots and SWE Turns with independently changing messages, tools, tool choice, and controls;
its result hook never mutates later context. Live-text-continuation remains a preparation-time
capability of pure-text ShareGPT/LooGLE Session Views, reduces each Turn to its new user message,
retains the recorded answer as a reference fact, and appends only successful actual assistant
text. Retry reuses the frozen request/context with a new Attempt, while skip and terminal error
actions retain the existing Session Error Policy semantics.

Prepared Workload metadata and identity include `context_mode` and its exact `turn_shape`, and
measured Scheduling Facts embed both values in the frozen Prepared Workload manifest. Evidence:
`tests/test_context_modes.py`, `tests/test_sharegpt_conversation_recipe.py`,
`tests/test_session_trace_profiles.py`, and `tests/test_unified_load_engine.py` (148 passed on
2026-08-19). Repository-wide non-E2E execution reached 1175 passes; two unrelated concurrent
architecture-gate failures remain, and 12 Docker-backed Ollama E2E tests could not start because
the local Docker daemon is unavailable.
