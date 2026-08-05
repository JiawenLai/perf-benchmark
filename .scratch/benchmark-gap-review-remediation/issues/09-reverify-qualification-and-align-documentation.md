# 09 — Reverify qualification and align capability documentation

**What to build:** Verify the complete remediation through the agreed public seams and make every user-facing capability claim match the resulting evidence. The final state is reproducible, bounded, secret-safe, and reviewable without relying on narrow unit success.

**Blocked by:** 03 — Prepare an exact fixed-workload plan before target I/O; 05 — Rehydrate a complete persisted Run on resume; 07 — Publish first-class robust Sweep Point evidence; 08 — Enforce the Production Trace header safety boundary.

Status: resolved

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

The final 2026-08-04 verification used the current dirty worktree relative to pinned baseline
`4c5ab8b5eaaec07b63fc9c21b9f9945f5d10ad18`:

- After final review remediation, `uv run pytest -q --ignore=tests/e2e`: `873 passed, 2 skipped`;
  the two opt-in gates below were executed separately earlier in the same verification campaign.
- `uv run pytest -q tests/e2e -s`: `29 passed in 182.89s` against disposable Docker/Ollama services;
  every collected E2E ran and none was skipped. The suite has independent scenarios for streaming,
  non-streaming, rerank, embedding, audio, multimodal, fixed sweep, adaptive SLO concurrency,
  seeded synthetic generation, request-rate/session scheduling, warmup isolation, retry recovery,
  HTML export, and length-pair selection.
- `PERF_RUN_MYSQL_TESTS=1 uv run pytest -q tests/test_mysql_integration.py -s`: `1 passed` against
  an isolated MySQL 8.4 container.
- `PERF_RUN_LARGE_DATA_TESTS=1 uv run pytest -q tests/test_dataset_memory.py::test_preparation_rss_is_flat_across_large_data_staircase -s`:
  100k/1m/2m RSS was `47.1875/47.25/47.234375 MiB`.
- `docker run --rm --pull=missing -v "$PWD/helm/perf-benchmark:/chart:ro" alpine/helm:3.17.3 lint /chart`:
  one chart linted, zero failed; only the optional icon recommendation was emitted.
- `uv lock --check`, Ruff, compileall, schema/example validation, package code-size gates,
  `git diff --check`, CLI/module help, and `uv build --out-dir /tmp/perf-benchmark-build-final.iOGThR`
  all passed. Build intermediates remain ignored and were not included in the worktree diff.

External public Hub access was not required: revision/fingerprint/fallback behavior is covered by
deterministic local doubles. The final Standards/Spec review and any remediation are recorded in the
implementation handoff for this worktree.
