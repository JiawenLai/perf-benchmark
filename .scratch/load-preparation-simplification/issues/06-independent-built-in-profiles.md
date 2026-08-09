# 06 — Migrate Independent Built-in Profiles

**What to build:** Move completion, embedding, rerank, and audio sources onto the same frozen Arrow Profile Route used by OpenAI Messages.

**Blocked by:** 04 — Complete the OpenAI Messages Profile Route; 05 — Harden Profile Lifecycle and Failure Boundaries.

**Status:** resolved

- [x] Each independent Profile publishes one strict Definition and uses only the stable Profile contract.
- [x] Completion, embedding, rerank, and audio records preserve their canonical input and request-control semantics.
- [x] Each Profile declares capabilities that agree with its actual canonical outputs.
- [x] Source order, identities, historical facts, and Media Locators remain deterministic and protocol-independent.
- [x] Unexpected schema and execution errors are terminal rather than silent rejections.
- [x] Existing protocol and dataset fixtures pass through one end-to-end Preparation seam for every input kind.

## Answer

Migrated completion, embedding, rerank, and audio source semantics onto dedicated built-in
Definitions using the frozen Arrow Profile contract. Each Definition is strict, independent-only,
versioned as `@2`, and declares the exact canonical input and media capabilities it publishes.
Canonical records retain deterministic source order and identity, User Key, timestamps, historical
token usage, and independent requested output limits. Audio retains a payload-free `MediaLocator`
through Prepared Dataset publication; selected workload materialization remains responsible for
turning it into a localized `MediaReference`.

Malformed nested request bodies, malformed usage, invalid controls, and schema failures now
terminate normalization with a payload-free `profile_normalization_failed` fact; they do not fall
back to top-level fields or become Normalization Rejections. Completion, embedding, rerank, and
audio fixtures are exercised through the same `DatasetPreparer.prepare_source` seam and reopened
from immutable Prepared Dataset artifacts.

Two-axis review against `ae629325` found and remediated one Standards finding: preparation-owned
`MediaLocator` remains a sibling type rather than a `MediaReference`, while `AudioInput` carries a
small structural locator contract and the audio Protocol explicitly rejects an unmaterialized
locator. This preserves the documented Locator/Reference boundary and prevents source locations
from reaching wire encoding. The only remaining baseline note was a judgement-call helper-shape
duplication between independent and existing source Profiles; it was left separate because the
source-specific mappings have no shared semantics and no compatibility layer is warranted.

Verification:

- `uv lock --check`: passed (`Resolved 74 packages`)
- focused Ticket 06 and related Profile/protocol tests: `113 passed`; boundary remediation tests: `34 passed`
- `uv run ruff check` on Ticket 06 files: passed (full-tree Ruff is blocked by an unrelated untracked Ticket 07 test's unused import)
- `uv run python -m compileall -q perf_benchmark`: passed
- `uv run pytest -q --ignore=tests/e2e`: `1046 passed, 1 skipped`
- `git diff --check`: passed
