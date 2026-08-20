# 03 — Complete the official Workload Plugin roster

**What to build:** all five workload modes are independently selectable complete Workload Plugins.
Each owns its scheduling configuration and private Policies while the Chassis continues to own
Logical Request, Attempt, Session, Permit, terminal, and fact semantics.

**Blocked by:** 01 — Execute one independent Plugin Run end to end.

**Status:** ready-for-agent

- [ ] Fixed concurrency, request rate, historical replay, fixed active sessions, and session request rate each own a strict schema, manifest, executable factory, and registration.
- [ ] Arrival, admission, ready selection, think time, context, retry, error, and warmup remain private implementation parts rather than public Activations.
- [ ] Every mode executes through the single canonical LoadEngine and bounded WorkloadFeed path.
- [ ] Independent and Session workloads preserve allocation, exhaustion, Permit, retry, drain, and terminal behavior.
- [ ] Invalid workload capability and configuration combinations fail before Dataset preparation or target I/O.
- [ ] Each mode completes a deterministic local Run with canonical facts and Plugin provenance.
- [ ] Per-Workload conformance and existing unified scheduling regression tests pass.
