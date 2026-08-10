# 13 - Session Empirical-random Generation

**What to build:** Extend empirical-random to session workloads by partitioning normalized source records
with the declared Conversation Partition Policy before model construction and emitting already-partitioned
generated Sessions.

**Blocked by:** 07 - Fixed Workload Construction and Conversation Partition; 12 - Independent Empirical-random
Model.

**Status:** ready-for-agent

- [ ] Source records are normalized and partitioned before the Empirical Workload Model observes Session
      membership, Turn order, and timing facts.
- [ ] Missing keys or timestamps required by the selected partition policy terminate preparation.
- [ ] Generated Sessions carry stable conversation keys, User Key where required, source request identities,
      Turn ordinals, and modeled timing facts.
- [ ] Generated Sessions are not repartitioned by User Key or idle gap after generation.
- [ ] Workload Construction validates nonempty Sessions, unique identities, and coherent ordinals exactly once.
- [ ] A complete generated Session remains an indivisible generation unit for later concurrency work.
