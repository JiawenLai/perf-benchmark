# 07 — Publish the cancellation configuration contract

**What to build:** CLI, configuration help, examples, provenance, and user documentation expose the final
request-level cancellation and unified retry/distribution contracts without obsolete fields or fallback behavior.

**Blocked by:** 01 — Unify the bounded Distribution contract; 02 — Validate cancellation and Output Chunk capabilities; 05 — Retry cancelled Logical Requests consistently; 06 — Persist cancellation facts and project cancellation metrics.

**Status:** complete — commit `123d1e4`; documentation, CLI, and provenance tests pass.

- [x] Configuration help and examples document chunk-only, time-only, combined, streaming, non-streaming, warmup, and retry behavior.
- [x] Documentation states that omission disables cancellation, empty configuration is invalid, and no probability field exists.
- [x] Explicit duration units, bounded distributions, final-value lognormal parameters, and half-up chunk conversion are documented once using canonical vocabulary.
- [x] Protocol capability and preflight error messages explain unsupported chunk cancellation directly.
- [x] Provenance displays the normalized effective cancellation and Request Retry policies without secrets or payloads.
- [x] Obsolete retry-turn and duplicate distribution documentation is removed without migration guidance or fallback examples.
- [x] CLI/help/configuration/documentation tests and diff checks pass.
