---
status: accepted
---

# Organize the benchmark lifecycle into three application stages

The benchmark lifecycle is organized as Workload Preparation, Load Execution, and Result Processing. Workload Preparation returns a protocol-independent Execution Plan, Load Execution consumes that plan and durably produces Persisted Run Facts, and Result Processing derives versioned Result Projections and performs reports, exports, or remote delivery. These are deep asynchronous interfaces in the application composition root rather than new public TOML sections or a mechanical reorganization of the lower-level packages.

The stages describe ownership, not a rule that each runs exactly once per Run. An adaptive Run may alternate Trial Load Execution and Trial Result Projection before choosing its next Trial, but it must use the same persisted-fact projection contract as final reporting. Target Preflight belongs to Workload Preparation, creates no Logical Request or Attempt, and is excluded from performance facts; online observations belong to Load Execution and are never authoritative results.
