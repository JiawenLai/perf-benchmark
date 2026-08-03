# 09 — Reverify qualification and align capability documentation

**What to build:** Verify the complete remediation through the agreed public seams and make every user-facing capability claim match the resulting evidence. The final state is reproducible, bounded, secret-safe, and reviewable without relying on narrow unit success.

**Blocked by:** 03 — Prepare an exact fixed-workload plan before target I/O; 05 — Rehydrate a complete persisted Run on resume; 07 — Publish first-class robust Sweep Point evidence; 08 — Enforce the Production Trace header safety boundary.

**Status:** resolved

- [x] The Application/CLI acceptance seam covers pre-target allocation failure, measured-window projection, complete resume, robust Sweep Point reporting, and measured client-health peaks with local deterministic services.
- [x] The resource-preparation seam covers safe publication, immutable revision evidence, cache reuse/corruption, Hub fallback, and redacted terminal errors for both datasets and tokenizers.
- [x] Configuration validation, canonical schema identity, formula/projection versions, schema export, CLI reference, report documentation, Docker/Helm resource policy, architecture maps, ADR references, and benchmark-gap status agree.
- [x] Documentation preserves the distinction between Bundled Resource and Runtime Artifact Cache and does not add downloaded public resources to release artifacts.
- [x] Production Trace documentation states the non-replayable header policy and names Parquet, dynamic headers, and route assignment as remaining limitations.
- [x] Lock-file validation, Ruff, compileall, focused regression suites, the complete non-E2E suite, architecture boundaries, code-size gates, release-asset checks, schema export consistency, and whitespace checks pass.
- [x] Relevant bounded-memory tests pass without materializing complete datasets, token arrays, request lists, diagnostic series, or repetition result corpora.
- [x] External Hub, Docker/real-model, MySQL, and explicitly gated large-data tests are run only when their environments are available; every unrun gate is listed in the final report.
- [x] A final two-axis review against the originating specification reports Standards and Spec findings separately and finds no unresolved issue from this remediation.
- [x] No generated databases, downloaded artifacts, secrets, logs, build outputs, IDE files, or unrelated user changes are included in the remediation diff.
- [x] The final implementation report distinguishes completed, deferred, unsupported, and unverified capabilities without claiming success from importability alone.

## Answer

Tickets 03-08 were reverified through the canonical Application, dataset preparation, result
projection, report, and protocol seams. Standards review findings were resolved by restoring
prepare-before-target documentation, versioning resume identity, moving HTTP/wire parsing back to
`protocols`, and keeping SQLite resume reads behind `run_blocking`. Spec review findings were
resolved with measured-end clipping, `skip_first_turn` eligibility, stable execution identity,
three-sample bootstrap intervals, failure-safe observer shutdown, and specific point failure reasons.

The complete non-E2E suite passes with 848 tests and two explicit environment skips. Ruff,
compileall, lock validation, code-size/architecture/release/schema tests, and `git diff --check` pass.
External Hub, Docker/Ollama, MySQL, and the explicitly gated large-data staircase were not run.
