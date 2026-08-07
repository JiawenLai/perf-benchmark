# 12 — Extract the async WorkloadPreparer

**What to build:** Put the complete data-processing stage behind one async application interface that returns a frozen Execution Plan and owns all preparation cleanup.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions; 11 — Feed only from Prepared Workload.

**Status:** resolved

- [x] WorkloadPreparer accepts a typed Preparation Intent rather than reinterpreting raw TOML.
- [x] It owns binding freeze, Trial descriptions, demand, Prepared Dataset, Selection, allocation, Prepared Workload, Feed Plans, and Execution Plan publication.
- [x] Optional Target Preflight is bounded, sanitized, and creates no Logical Request, Attempt, or result metric.
- [x] The preflight position follows tokenizer and capability dependencies but always precedes benchmark Attempts.
- [x] Blocking dataset, tokenizer, media, and persistence work remains bounded behind the async stage interface.
- [x] Cancellation and failure publish no partial success reference and clean incomplete sensitive artifacts.

## Answer

Added async `WorkloadPreparer.prepare(PreparationIntent) -> ExecutionPlan`. It owns tokenizer
resolution, component freeze, Prepared Dataset scope, Trial descriptions, Selection demand/allocation,
Prepared Workload publication, bounded Target preflight, and diagnostics probe ordering. Blocking work
runs behind the async thread boundary, and the owning orchestration retains the acquired scope for
audited cancellation/failure cleanup before any success reference is published.
