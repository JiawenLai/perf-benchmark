# 11 - Route Adaptive and Length-Pair Preparation Through the Workflow

**What to build:** Migrate adaptive Sweep and length-pair Sweep to the same `Trial Preparation`
workflow while keeping adaptive lazy claiming internal and preserving input/output condition semantics.

**Blocked by:** 10 - Route Single and Fixed Trial Preparation Through One Workflow.

Status: resolved

- [x] Adaptive claims use the canonical demand, shortfall, and allocation identity rules.
- [x] Length-pair input filtering and output-token override remain distinct and reproducible.
- [x] Adaptive and fixed paths persist isomorphic warmup/measured/rank/hash facts.
- [x] Seeded adaptive planning remains deterministic across repeated preparation.
- [x] Existing adaptive capacity-search behavior remains unchanged at the application seam.

## Answer

Adaptive lazy claims now use SelectionAllocator counts, WarmupDemand rounding, canonical shortfall,
and frozen allocation identity. Length-pair filtering remains distinct from output-token override.
