# 01 — Require Explicit Dataset Profiles

**What to build:** Make every source-backed Dataset Preparation Route require an explicit Dataset Compatibility Profile during configuration, while source-free generation remains explicitly Profile-free.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] A source-backed Route without `dataset.profile` fails during strict configuration validation before source, tokenizer, target, or cache I/O.
- [x] `tokenizer-random` forbids both a Dataset Source and a Profile.
- [x] `text-token-random` and `empirical-random` require a Dataset Source and Profile.
- [x] Automatic Profile requests, probes, detection results, rankings, fallback, and related CLI text are removed.
- [x] Retired automatic behavior is rejected directly; no compatibility alias or migration layer is added.
- [x] Source and all three Generation Route configuration tests cover the accepted and rejected shapes.

## Answer

Both strict dataset configuration models now require a non-empty explicit Profile for every source-backed route, reject the retired `auto` request, and keep `tokenizer-random` source- and Profile-free. Route intent and resolution no longer carry automatic Profile requests or probe results. Profile probing/detection APIs, detection facts in prepared metadata, implicit CLI Profile defaults, and automatic CLI display text were removed. Source-free route resolution completes before Profile discovery, so an unrelated external Profile failure cannot block `tokenizer-random`.

Verification: `uv run pytest -q --ignore=tests/e2e`, focused route/Profile tests (53 passed), `uv run ruff check perf_benchmark tests`, `uv run python -m compileall -q perf_benchmark`, and `git diff --check`.
