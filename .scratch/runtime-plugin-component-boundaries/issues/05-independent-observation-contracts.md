# 05 — Separate Client Health, Target Diagnostics, and Host Telemetry

**What to build:** Establish three independent Typed Host Contracts for Client Health, Target
Diagnostics, and Host Telemetry. Each observation integration must have its own identity, sampling
window, availability, failure fate, and provenance, while remaining unable to redefine benchmark facts
or replace the Workload/Protocol execution path.

**Blocked by:** 03 — Make LoadEngine the sole Runtime scheduling authority

**Status:** resolved

- [x] Client Health, Target Diagnostics, and Host Telemetry are distinct typed contracts with no shared public provider Slot.
- [x] Optional observation failure retains sanitized diagnostics and does not replace a required Plugin or alter scheduling behavior.
- [x] Observation samples are bounded, attributed to the correct Run/Trial window, and separated from authoritative latency, throughput, and quality facts.
- [x] Web and headless Hosts expose equivalent observation semantics through the shared Run Control.
- [x] Tests prove independent provenance, failure isolation, bounded collection, and the rule that Online Observation cannot determine formal Result Projection values.

## Answer

Client Health, Target Diagnostics, and Host Telemetry are three separate Typed Host Contracts with independent `client-health`/`target-diagnostics`/`host-telemetry` Slots and `authority=diagnostic`. `test_health_diagnostics`, `test_server_diagnostics`, and `test_telemetry` cover bounded collection, failure isolation, and the rule that Online Observation never sets formal projection values.
