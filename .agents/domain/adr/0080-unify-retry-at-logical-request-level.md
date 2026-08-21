# Unify retry at the Logical Request level

Retry applies to a Logical Request rather than only to a Session Turn: independent requests and Session Turn
requests both retain their request identity and create a new Attempt. The old `retry-turn` configuration and
terminology are removed without a compatibility layer because cancellation and other Attempt outcomes need one
consistent retry contract across every workload mode; every retry independently resamples Attempt-scoped
stochastic policies such as response cancellation thresholds.
