# 03 - Migrate Trial and Warmup Planner Execution

**What to build:** Make Single/Sweep Trial Planner and Warmup Planner execution use only frozen Plugin
bindings while preserving Trial descriptions, warmup defaults, plugin order, and manifest facts.

**Blocked by:** 01 - Establish Frozen Plugin Execution Authority.

Status: resolved

- [x] Trial Planner and Warmup Planner factories receive strict config reconstructed from bindings.
- [x] Single, fixed Sweep, adaptive Sweep, length-pair, request warmup, and first-turn warmup preserve their current behavior.
- [x] Same-name/different-config planner inputs fail before Trial Preparation publishes artifacts.
- [x] Trial plugin binding identity and normalized config remain stable in Run Provenance.
- [x] Application tests prove source config mutation cannot alter a frozen planner.

## Answer

Trial and Warmup Planners are reconstructed from ComponentGraph bindings before preparation. The
single, fixed, adaptive, length-pair, request-warmup, and first-turn paths retain their accepted facts.
