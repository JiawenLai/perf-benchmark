# 11 — Drive Random Generation from the Global Seed

**What to build:** Make all random Dataset Generation Modes derive deterministic, isolated random streams from the single top-level Global Seed.

**Blocked by:** 01 — Require Explicit Dataset Profiles.

**Status:** resolved

- [x] Generation Mode configuration no longer exposes a nested seed.
- [x] Tokenizer-random, text-token-random, and empirical-random derive each independent unit or complete Session stream from Global Seed and stable ordinal/domain labels.
- [x] Worker index, worker count, scheduling order, and process completion order do not change generated content or output order.
- [x] Different stochastic domains do not share mutable random state.
- [x] Retired nested seed input is rejected without a compatibility translation.
- [x] One-worker and multi-worker tests produce identical canonical records and artifact order for every Generation Route.

## Answer

Removed nested Generation Mode seeds from both strict configuration models. Preparation now receives the
top-level Global Seed, derives labeled streams for each generation mode/unit/domain, and passes the seed
through the application and cache boundaries. Worker batches remain bounded and merge by ordinal. Dataset
stats reservoir sampling also derives isolated labeled streams. Non-random source preparation uses a
seed-neutral cache identity.

Verification: `uv run pytest -q tests/test_global_seed_generation.py tests/test_deterministic_generation_concurrency.py tests/test_generation_modes.py tests/test_tokenizer_random_generation.py tests/test_text_token_random_generation.py tests/test_empirical_random_generation.py tests/test_dataset_stats.py tests/test_dataset_preparer.py tests/test_code_size_gates.py` (46 passed); `uv run pytest -q --ignore=tests/e2e` (1022 passed, 1 skipped); `uv run ruff check perf_benchmark tests`; `uv run python -m compileall -q perf_benchmark`; `uv lock --check`; `git diff --check`.
