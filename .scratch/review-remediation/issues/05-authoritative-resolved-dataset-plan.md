# 05 — Authoritative resolved dataset plan

**What to build:** Dataset graph construction produces one frozen resolved plan, and preparation executes that plan without repeating component selection or compatibility decisions.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] The resolved plan contains ordered Reader, Adapter, zero-or-more Transform, and Builder bindings plus the effective construction inputs.
- [x] Preparation performs no registry resolution or second unit-kind, builder, transform, or capability inference.
- [x] Custom frozen bindings execute even when registry lookup is unavailable.
- [x] Transform order and complete binding configuration remain part of the prepared cache identity and manifest.
- [x] Selector and orderer remain separate downstream selection bindings.
- [x] Focused component/dataset tests, Ruff, and compile checks pass.

## Resolution

Dataset format, unit kind, Adapter capability, Transform, and Builder decisions now live in one immutable
Resolved Dataset Plan. ComponentGraph freezes that plan and preparation only instantiates its factories;
offline callers explicitly resolve once when they have no graph. Frozen custom Transform order and full
binding manifests remain in prepared cache identity, while selector/orderer remain downstream. The
component/plan slice passed 18 tests and the principal Reader/Adapter paths passed 32 tests, together
with Ruff and compileall.
