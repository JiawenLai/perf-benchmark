---
status: accepted
---

# Version result projections and processing attempts

Load Execution is complete only after raw facts and terminal states are durable. Result Processing consumes only self-contained, payload-free Persisted Run Facts and never reopens Prepared Dataset or Prepared Workload artifacts. A Projection Execution records one attempt to derive a result; success atomically publishes the current Result Projection identified by the input facts, projection contract, and formula version. Raw facts remain immutable, while a changed formula replaces the Trial's current metric points so reports never mix formula versions.

Adaptive planning must wait for the canonical Trial Result Projection rather than use online observations. Reports, exports, and remote synchronization each create an independent Post-process Execution against an identified projection, and their failure or retry never changes a completed Run or Result Projection. An interrupted Run may retain diagnostic facts and projections but cannot be promoted to a formal performance conclusion.
