---
status: accepted
---

# Use round-robin as the Session baseline

All Session workload modes use round-robin as the deterministic baseline Ready Session Selection policy.
FIFO is removed because queue arrival order is affected by response latency and think-time completion, while
round-robin preserves stable fairness across ready Sessions. Random selection may replace or probabilistically
mix with round-robin through the Ready Session Selection Slot, but neither policy changes Session membership,
Turn order, think time, arrival rate, or the Engine's in-flight bound.
