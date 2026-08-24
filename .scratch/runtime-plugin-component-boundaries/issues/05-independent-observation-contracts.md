# 05 — Separate Client Health, Target Diagnostics, and Host Telemetry

**What to build:** Establish three independent Typed Host Contracts for Client Health, Target
Diagnostics, and Host Telemetry. Each observation integration must have its own identity, sampling
window, availability, failure fate, and provenance, while remaining unable to redefine benchmark facts
or replace the Workload/Protocol execution path.

**Blocked by:** 03 — Make LoadEngine the sole Runtime scheduling authority

**Status:** ready-for-agent

- [ ] Client Health, Target Diagnostics, and Host Telemetry are distinct typed contracts with no shared public provider Slot.
- [ ] Optional observation failure retains sanitized diagnostics and does not replace a required Plugin or alter scheduling behavior.
- [ ] Observation samples are bounded, attributed to the correct Run/Trial window, and separated from authoritative latency, throughput, and quality facts.
- [ ] Web and headless Hosts expose equivalent observation semantics through the shared Run Control.
- [ ] Tests prove independent provenance, failure isolation, bounded collection, and the rule that Online Observation cannot determine formal Result Projection values.
