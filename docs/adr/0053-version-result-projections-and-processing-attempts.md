---
status: accepted
---

# Version result projections and processing attempts

Load Execution is complete only after raw facts and terminal states are durable. Result Processing consumes only self-contained, payload-free Persisted Run Facts and never reopens Prepared Dataset or Prepared Workload artifacts. A Projection Execution records one attempt to derive a result; success atomically publishes an immutable Result Projection identified by the input facts, projection contract, and formula version, while a changed contract or formula creates a coexisting projection instead of overwriting history.

Adaptive planning must wait for the canonical Trial Result Projection rather than use online observations. Reports, exports, and remote synchronization each create an independent Post-process Execution against an identified projection, and their failure or retry never changes a completed Run or Result Projection. An interrupted Run may retain diagnostic facts and projections but cannot be promoted to a formal performance conclusion.
