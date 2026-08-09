# 04 — Complete the OpenAI Messages Profile Route

**What to build:** Run an OpenAI Messages source end to end through the fixed Loader, Arrow Profile contract, Canonical Workload Records, Workload Candidates, and an immutable Prepared Dataset.

**Blocked by:** 03 — Establish the Profile Arrow Host Contract.

**Status:** resolved

- [x] Required OpenAI Messages source fields map exactly to canonical identity, model input, User Key, timestamps, and Historical Token Usage.
- [x] Optional tools, Historical Response, request controls, and Media Locators retain their declared canonical meanings.
- [x] Complete source scope is normalized before publication; an invalid unselected record remains terminal.
- [x] Duplicate source request identities fail atomically without publishing a partial Prepared Dataset.
- [x] Intentional filters, if declared, become payload-free Normalization Rejections.
- [x] One high-level Preparation test reopens the published canonical records, candidates, membership, counts, and artifact identity.

## Answer

Completed the `openai-messages` source Route through the fixed Loader, Profile Arrow contract,
Canonical Workload Records, Workload Candidates, membership, and immutable Prepared Dataset
publication. Explicit top-level `max_tokens` now becomes the Requested Output Limit independently
of Historical Token Usage, `response_body_content` is retained only as a string Historical Response,
and the changed Profile semantics are identified as `openai-messages@2` so reusable cache keys do not
reuse version-1 artifacts. The Profile declares no intentional filters; the high-level artifact test
confirms a complete, payload-free empty Normalization Rejection relation.

TDD covered the high-level `DatasetPreparer.prepare` seam for exact canonical mappings, tools,
request controls, relative Media Locators, Historical Response, candidates, membership, counts, and
artifact identity. It also covers late invalid records and non-text Historical Responses as terminal
before publication, plus duplicate source identities as an atomic failure.

Two-axis review against `05fcba7` reported no Standards findings. Spec review found one P2 Profile
versioning issue; bumping the Profile to version 2 and updating identity expectations resolved it, and
the Spec re-review reported no remaining findings.

Verification:

- `uv lock --check`: passed (`Resolved 74 packages`)
- `uv run ruff check perf_benchmark tests`: passed
- `uv run python -m compileall -q perf_benchmark`: passed
- focused pytest: `47 passed in 21.59s`
- `uv run pytest -q --ignore=tests/e2e`: `988 passed, 1 skipped in 99.15s`
- skipped gate: `PERF_RUN_LARGE_DATA_TESTS=1` was not set for the 100k/1m/2m memory test
