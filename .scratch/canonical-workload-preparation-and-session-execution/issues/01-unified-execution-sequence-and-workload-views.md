# 01 — Establish the unified Execution Sequence and Workload View contract

**What to build:** Give benchmark operators one preparation and execution contract in which an independent Request is a one-Turn Execution Sequence and a Session is a multi-Turn Execution Sequence. Request View must consume only explicit Request Projection candidates, Session View must consume only explicit Session Membership and Turn order, and both must reach the existing unified Load Engine through one frozen plan.

**Blocked by:** None — can start immediately

**Status:** resolved

**Answer:** The unified workload construction path treats explicit Request Projection identities as the only Request View candidates and explicit Session Membership plus contiguous Turn order as the only Session View candidates. Session construction does not infer identity from `user_key`; both one-Turn Requests and multi-Turn Sessions continue through the same Execution Sequence and Trial preparation seam. Focused tests cover source-session lineage isolation and explicit cross-user Session membership.

- [x] One-Turn and multi-Turn workloads share one Execution Sequence, next-Turn, Logical Request, and Attempt lifecycle without separate request/session execution engines.
- [x] Request View consumes only Profile-declared Request Projection identities; Source Session Population is retained only as lineage and never controls Request Selection, Allocation, or dispatch.
- [x] Session View consumes only Profile-declared Session Membership and authoritative contiguous Turn order; User Key, timestamps, adjacency, and idle-gap inference cannot create Sessions.
- [x] Selection and preparation operate on complete Execution Sequence candidates, never individual interior Turns.
- [x] `WorkloadPreparer.prepare` freezes the selected Workload View and Execution Sequence identities before the unified Load Engine runs.
- [x] Existing one-Turn request behavior, Logical Request facts, Attempt facts, request-rate permits, and in-flight concurrency remain externally unchanged.
- [x] Focused integration tests execute at least one one-Turn Sequence and one explicit multi-Turn Sequence through the same Trial seam.
