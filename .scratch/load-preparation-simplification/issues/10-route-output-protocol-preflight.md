# 10 — Validate Route Output and Run Target Preflight on Demand

**What to build:** Validate Protocol compatibility against the Route's final canonical output and contact the target only when authoritative model identity or tokenizer resolution requires it.

**Blocked by:** 09 — Freeze the Runtime Component Graph Handoff.

**Status:** resolved

- [x] Every Route exposes exactly one final canonical input kind independent of its source Profile input.
- [x] Static Protocol compatibility uses the Route output kind and rejects unsupported combinations before Trial or Attempt creation.
- [x] Source Profile capabilities cannot incorrectly reject or admit a generated output kind.
- [x] An explicit model and usable tokenizer avoid unnecessary target preflight during preparation.
- [x] Missing authoritative model identity or model-dependent tokenizer resolution triggers one bounded, sanitized preflight.
- [x] Preflight creates no Logical Request, Attempt, or benchmark performance fact.
- [x] Tests cover valid cross-kind generation, invalid Protocol combinations, zero-I/O failures, and conditional preflight.

## Answer

Workload preparation now validates the resolved route's canonical input kind before
tokenizer resolution, target contact, or trial preparation. Component graph assembly receives
that final kind explicitly, so source Profile capabilities no longer decide generated route
compatibility. A target preflight occurs only when `target.model` is absent, before a
model-dependent tokenizer is resolved; configured models with usable local tokenizers do not
contact the target. The failure path has no dataset scope or trial artifacts, so it cannot
create benchmark requests, attempts, or facts.

Verification:

- focused route protocol, route lifecycle, component, protocol, and vector suite: `79 passed`
- `uv run ruff check` for changed production and test files: passed
- `git diff --check`: passed
- standards review: no findings
- spec review: one missing preflight-artifact regression test found and added; no remaining findings
- full non-E2E suite: unrelated `tests/test_client_overhead.py` timing budget failure
  (`3.792 ms` measured vs `3.000 ms` budget after 157 passing tests)
