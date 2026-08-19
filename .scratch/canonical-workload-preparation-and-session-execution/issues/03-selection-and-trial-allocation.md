# 03 — Select before materialization and freeze Trial Allocation

**What to build:** Let operators apply one deterministic Selection Policy to lightweight complete Execution Sequence candidates, see every population reduction, and freeze Trial Allocation before expensive request, protocol, token, or media materialization.

**Blocked by:** 01 — Establish the unified Execution Sequence and Workload View contract; 02 — Publish a columnar Prepared Dataset and Population Count Ledger

**Status:** resolved

- [ ] Selection queries canonical records and the chosen Workload View directly, without publishing a Selection directory, item relation, or SQLite Selection store.
- [ ] Selection freezes policy identity, demand, eligible count, selected count, dense Prepared Workload ranks, selected identity hash, and payload-free diagnostics.
- [ ] Request View Selection uses only Request Projection candidates; Session View Selection accepts or rejects each complete Session as one candidate.
- [ ] Complete-Sequence protocol, media, message, tool, tool-result, request-control, and Turn validation prevents partial Session Selection or interior Turn removal.
- [ ] Trial Allocation is frozen from selected rank space before Prepared Workload materialization and never extends during Load Execution.
- [ ] Warmup and measured assignment, reuse/disjointness, and bounded cycle behavior use complete Execution Sequences rather than Turn counts.
- [ ] Candidate shortfall reports eligible, selected, required, warmup, measured, and missing counts before any HTTP request or selected workload materialization.
- [ ] Deterministic Selection and Allocation tests cover fixed demand, quota/order behavior, disjoint ranks, cycle, and zero-candidate terminal failure.

## Answer

Resolved by the frozen logical Selection and Trial Allocation path. Selection operates on the
canonical workload relations, validates complete sequence candidates, freezes identity/count/hash
metadata, and materializes only selected ranks into the Prepared Workload. Trial allocation is
claimed from the frozen rank space before execution, with explicit shortfall and cycle semantics.
Focused selection, policy, fixed-allocation, and adaptive shortfall tests pass (54 passed on
2026-08-19).
