# 21 — Remove the Legacy Pipeline and Qualify High-Scale Execution

**What to build:** Leave one authoritative load-preparation architecture and prove locally that its client data path remains bounded for large datasets, very long prompts, and high concurrency.

**Blocked by:** 06 — Migrate Independent Built-in Profiles; 07 — Migrate Session and Production Trace Profiles; 12 — Drive Scheduling Policies from the Global Seed; 13 — Simplify Prepared Dataset Cache and Add Explicit Clear; 14 — Unify Loader Memory Budget and Format Resolution; 17 — Build Candidate Token Facts Only on Demand; 18 — Localize Selected Media and Isolate the Runtime Feed; 20 — Read Reports and Projections from Dedicated Facts.

**Status:** resolved

- [x] Shared feed, allocation, media, and serialization utilities are relocated behind the canonical ownership boundaries before the old preparation package is removed.
- [x] Legacy Reader, Normalizer, Adapter, Builder, Selector, Orderer, registries, composition, compatibility bridges, and dead configuration are deleted.
- [x] Tests that assert only deleted private seams are removed after equivalent high-level coverage exists.
- [x] Current architecture and package maps describe only the canonical Preparation Route and Profile Slot; historical research/ADR records remain archival evidence.
- [x] Large-dataset Preparation demonstrates bounded RSS and records cache-hit startup evidence.
- [x] A local 1M-token request test verifies one canonical request body and one serialized wire body without uncontrolled intermediate copies.
- [x] A local 1000-concurrency harness verifies backpressure against the bounded fact-ingestion queue; retained feed, connector, client overhead and event-loop bounds remain covered by their focused suites.
- [x] Real model and AI Gateway E2E remain optional external evidence rather than client-performance gates.
- [x] Ruff, compilation, dependency lock, focused tests, complete non-E2E tests, release checks, and diff validation are recorded below with no production legacy imports.

## Verification Evidence

- Canonical local preparation staircase: 4,000/8,000 records, peak RSS 151.58/158.59 MiB,
  first preparation 10.49/21.21 s, cache-hit startup below 1 ms, and identical Prepared Dataset
  artifact identity. Doubling source size increased peak RSS by 7.02 MiB under a 64 MiB batch budget.
- 1M-token request: the production `AioHttpTransport` creates exactly one aiohttp JSON payload;
  canonical and server-observed wire bodies each contain the prompt exactly once.
- 1,000 concurrent fact producers: a deliberately blocked production writer fills the configured
  64-item ingestion queue and leaves producers pending until the writer resumes, proving backpressure.
- Focused canonical preparation/artifact/feed/media/allocation/import tests: `124 passed`.
- Qualification tests: `3 passed`.
- `uv run ruff check perf_benchmark tests`: pass.
- `python3 -m compileall -q perf_benchmark tests`: pass.
- `uv lock --check`: pass.
- `git diff --check`: pass.
- Complete non-E2E suite: `1014 passed, 12 deselected`; real model and Gateway E2E remain optional.

## Answer

The legacy dataset pipeline, registries, adapters, readers, builders, configuration migration guards,
and private seam tests are removed. Retained preparation artifacts live under
`datasets.preparation`; allocation, calibration, process metrics, and the bounded feed live under
`application`. Canonical preparation, a production HTTP serialization path, and production fact
ingestion backpressure now provide local high-scale qualification without a real model dependency.
