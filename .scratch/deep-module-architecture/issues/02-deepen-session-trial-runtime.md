# 02 — Deepen Session Trial runtime ownership

**What to build:** Run Session workloads through the same deep Trial runtime module using a distinct private Session state variant that owns Session and Turn transitions, readiness, timers, references, bounds, and cleanup without redefining Independent requests as Sessions.

**Blocked by:** 01 — Deepen Independent Trial runtime ownership.

Status: resolved

- [x] Fixed active Sessions and Session request rate complete full public-seam Trials through the private Session runtime variant.
- [x] Active, ready, thinking, and in-flight Session state is transitioned only through typed runtime operations.
- [x] Each Session retains ordered Turn execution, context continuity, and at most one in-flight Turn.
- [x] Arrival, think-time, retry, skip, end-Session, abort, duration exhaustion, drain, and cancellation semantics remain unchanged.
- [x] Active Sessions, Attempt tasks, timers, and stable references remain within their existing count/MB ceilings.
- [x] Session terminal facts release runtime, ready, thinking, timer, and Attempt references within the same lifecycle cycle.
- [x] Independent and Session state remain distinct private variants and persisted domain facts remain unchanged.
- [x] Compact internal-seam tests avoid inspecting concrete collections; all relevant public Session contract tests pass.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
