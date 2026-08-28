---
status: accepted
---

# Share one Canonical Dataset across Workload Views

Dataset Loading and Profile normalization produce one immutable Canonical Dataset independently of Trial
kind. Request View and Session View are separate downstream projections of that dataset: Request View emits
one Independent Request per Canonical Request Record, while Session View groups explicit `session_key` and
`turn_ordinal` facts into complete Sessions. Each view has its own Selection, Prepared Workload identity, and
Trial Allocation, but neither reruns Profile normalization or allows scheduling policy to alter source
semantics. Request View consumes and allocates only Request Projection candidates; a source Session Population
may remain as lineage and preparation statistics but never controls Request scheduling. Session View consumes
and allocates only complete Session Sequence candidates. This preserves one source snapshot while allowing the
same ShareGPT, LooGLE, or SWE data to be replayed as either independent requests or ordered Sessions without
mixing their population or allocation authorities.
