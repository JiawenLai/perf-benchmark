# 07 - Fixed Workload Construction and Conversation Partition

**What to build:** Replace configurable WorkloadBuilder and implicit conversation grouping with chassis-owned
Workload Construction selected from canonical unit kind and a fixed Conversation Partition Policy for source
Session workloads.

**Blocked by:** 04 - DatasetPreparer Source Route; 06 - Migrate Remaining Built-in Profiles.

**Status:** ready-for-agent

- [ ] Independent canonical records become Workload Candidates through the fixed independent construction
      path without a public builder binding.
- [ ] Session source records use only an explicit Conversation Key policy or User Key plus declared idle-gap
      policy; no adjacency or default grouping is guessed.
- [ ] Missing required identity or timestamp terminates preparation rather than filtering the record.
- [ ] Workload Construction validates unique identities, nonempty Sessions, stable source order, and coherent
      Turn ordinals.
- [ ] Generated-session membership remains a supported input fact and is not repartitioned.
- [ ] Orderer and Selector receive complete canonical candidates and no raw source representation.
