---
status: accepted
---

# Use one top-level global seed

Configuration contains one top-level Global Seed and no Module-local seed fields. Each stochastic Module
derives an isolated random stream for its fixed purpose, while non-random loading, normalization, ordering,
quota, allocation, and execution paths never read the seed. Isolated streams prevent one Module's random
draw count from changing another Module's output without exposing per-Module seed configuration.
