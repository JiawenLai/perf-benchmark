# 05 — Rehydrate a complete persisted Run on resume

**What to build:** Make resume return and report a complete persisted Run rather than only the Trials executed by the current process. Completed Trials remain immutable and are reconstructed from canonical facts without sending their workload again.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] One persisted-Run projection loads completed Trial identities, workloads, and typed summaries from canonical metric facts in stable Trial-plan order.
- [x] A partial resume returns both previously completed Trials and newly completed Trials exactly once.
- [x] A fully completed resume executes no benchmark requests and returns a non-empty complete Run result.
- [x] Console progress finalization does not index an empty tuple and reports the final persisted Trial consistently.
- [x] Reporter and exporter plugins consume the complete Run view, so fresh and resumed output contain the same Trial set.
- [x] CLI exit status evaluates failures, sweep guards, and qualification across every persisted Trial rather than only new work.
- [x] Existing incomplete or failed Trial facts are handled by an explicit refusal with trial identity and status; resume never silently overwrites them.
- [x] Resume rejects stable identity mismatches across prepared snapshot, selection/allocation, workload, seed, plugin bindings, resource identity, and projection policy.
- [x] Volatile clock anchors and redacted credential values do not create false mismatches, and no secret is persisted to strengthen resume identity.
- [x] Resume remains idempotent across repeated invocations of an already completed Run.
- [x] Application and CLI tests cover interruption after one repetition, partial completion, full completion, incomplete Trial refusal, manifest mismatch, reporter output, and exit codes.
- [x] Documentation states exactly which Trial states are resumable and which require a new Run ID.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
