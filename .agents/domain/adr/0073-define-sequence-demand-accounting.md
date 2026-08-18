---
status: accepted
---

# Define Sequence demand accounting

Preparation and Trial Allocation demand complete Execution Sequences. In Request View one Sequence is one
Request Projection; in Session View one Sequence is one complete Session. `measured_candidates_count` and the
Trial Session Supply therefore count Sequences, never Turns. Runtime Active Session Capacity counts admitted
Session Sequences, the in-flight limit counts concurrent Turns, and the request-rate Permit stream consumes one
Permit for each dispatched Turn's Logical Request. A single-Turn Request View only makes these counts numerically
equal; it does not merge their identities or reporting facts.
