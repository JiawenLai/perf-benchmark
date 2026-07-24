# 09 — Freeze complete dataset construction inputs

**What to build:** Dataset preparation executes one immutable Resolved Dataset Plan containing every
effective Reader, Adapter, Transform, and Builder construction input, so prepared data and its manifest
prove the exact frozen component behaviour.

**Blocked by:** 08 — Deep-freeze frozen plugin bindings.

**Status:** resolved

- [x] The resolved plan contains ordered bindings, capabilities, and all effective construction inputs,
  including conversation-building settings.
- [x] Preparation instantiates the frozen plan without registry lookup or a second format, unit-kind,
  builder, transform, or compatibility decision.
- [x] Frozen custom factories still execute when registry lookup is unavailable.
- [x] Changing any effective construction input changes the binding manifest and prepared cache identity.
- [x] Selector and orderer remain separate downstream selection concerns.
- [x] Focused public-seam tests, Ruff, compile checks, and diff checks pass with bounded datasets.

## Resolution

Resolution now records every built-in Reader, Adapter, Transform, and Builder construction input and
binds immutable serialized configuration snapshots into zero-argument factories that reconstruct the
declared public factory arguments. Preparation executes only this plan; conversation settings and
batch/tokenizer inputs remain part of manifest and cache identity.
