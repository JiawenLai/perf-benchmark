---
status: accepted
---

# Apply one global priority before user quota

`per-user-quota` uses the default Selection Order for the complete candidate population, retains each user's
highest-priority candidates up to the configured quota, and emits the retained candidates in that same
global order. The default is chronological when every candidate has a Historical Start and Dataset Source
Order when none has one; mixing present and absent Historical Starts is invalid. The policy does not use a
seed, stable hash, or user round-robin, keeping quota membership and final Selection Order governed by one
non-random reproducible rule.
