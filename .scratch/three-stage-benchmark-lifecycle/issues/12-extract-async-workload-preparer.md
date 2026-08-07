# 12 — Extract the async WorkloadPreparer

**What to build:** Put the complete data-processing stage behind one async application interface that returns a frozen Execution Plan and owns all preparation cleanup.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions; 11 — Feed only from Prepared Workload.

**Status:** ready-for-agent

- [ ] WorkloadPreparer accepts a typed Preparation Intent rather than reinterpreting raw TOML.
- [ ] It owns binding freeze, Trial descriptions, demand, Prepared Dataset, Selection, allocation, Prepared Workload, Feed Plans, and Execution Plan publication.
- [ ] Optional Target Preflight is bounded, sanitized, and creates no Logical Request, Attempt, or result metric.
- [ ] The preflight position follows tokenizer and capability dependencies but always precedes benchmark Attempts.
- [ ] Blocking dataset, tokenizer, media, and persistence work remains bounded behind the async stage interface.
- [ ] Cancellation and failure publish no partial success reference and clean incomplete sensitive artifacts.
