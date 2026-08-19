# 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**What to build:** Let operators prepare representative conversation datasets through explicit Profile semantics, choosing either one final-context Request or one complete ordered Session without teaching the engine dataset-specific fields.

**Blocked by:** 02 — Publish a columnar Prepared Dataset and Population Count Ledger; 03 — Select before materialization and freeze Trial Allocation; 04 — Publish a unified Prepared Workload and bounded Feed

**Status:** resolved

- [x] ShareGPT and LooGLE Profiles preserve complete user/assistant conversation order and emit explicit Session Membership and Turn order.
- [x] Their Request Projection names exactly one final user Turn with its complete preceding context; intermediate Turns are not emitted as independent Requests.
- [x] Their Session View produces one complete multi-Turn Execution Sequence without deriving it from Request Projection or source adjacency.
- [x] SWE Profile maps `token_name` to explicit Session Membership and `created` to authoritative Turn order during preparation only.
- [x] Every SWE source file remains one complete Turn Request Snapshot with its own messages, tools, tool choice, and request controls; these values may change between Turns.
- [x] Ambiguous or non-contiguous declared Turn order rejects the complete Session with a stable reason and updates Population Count Ledger facts.
- [x] Tool Definitions, Tool Calls, Tool Results, historical responses, and source identities survive canonical preparation without provider-wire interpretation.
- [x] Fixtures from all three dataset families verify both supported Workload Views, exact Session/Request counts, Turn order, and per-Turn tool changes.

## Answer

Resolved by the existing explicit conversation Profile implementation. ShareGPT and LooGLE
expand each source conversation into ordered canonical Turn snapshots, publish one Request
Projection only for the final user Turn with its accumulated context, and independently publish
complete Session Membership. SWE retains each source row as a self-contained snapshot, maps
`token_name` and `created` during preparation, preserves per-Turn tools, tool choice, message
extras, controls, historical responses, and rejects an ambiguous Session atomically with the
stable `ambiguous-turn-order` reason. The columnar Prepared Dataset journal supplies the resulting
accepted, rejected, Request Projection, and Session population facts.

Evidence: `tests/test_sharegpt_conversation_recipe.py`,
`tests/test_session_trace_profiles.py`, and `tests/test_context_modes.py` (46 passed on
2026-08-19).
