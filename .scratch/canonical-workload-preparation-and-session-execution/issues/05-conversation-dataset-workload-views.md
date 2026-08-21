# 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**What to build:** Let operators prepare representative conversation datasets through explicit Profile semantics, choosing either one final-context Request or one complete ordered Session without teaching the engine dataset-specific fields.

**Blocked by:** 02 — Publish a columnar Prepared Dataset and Population Count Ledger; 03 — Select before materialization and freeze Trial Allocation; 04 — Publish a unified Prepared Workload and bounded Feed

**Status:** ready-for-agent

- [ ] ShareGPT and LooGLE Profiles preserve complete user/assistant conversation order and emit explicit Session Membership and Turn order.
- [ ] Their Request Projection names exactly one final user Turn with its complete preceding context; intermediate Turns are not emitted as independent Requests.
- [ ] Their Session View produces one complete multi-Turn Execution Sequence without deriving it from Request Projection or source adjacency.
- [ ] SWE Profile maps `token_name` to explicit Session Membership and `created` to authoritative Turn order during preparation only.
- [ ] Every SWE source file remains one complete Turn Request Snapshot with its own messages, tools, tool choice, and request controls; these values may change between Turns.
- [ ] Ambiguous or non-contiguous declared Turn order rejects the complete Session with a stable reason and updates Population Count Ledger facts.
- [ ] Tool Definitions, Tool Calls, Tool Results, historical responses, and source identities survive canonical preparation without provider-wire interpretation.
- [ ] Fixtures from all three dataset families verify both supported Workload Views, exact Session/Request counts, Turn order, and per-Turn tool changes.
