# 02 - Expand Record Normalizer contract

**What to build:** Introduce the frozen batch-in/batch-out Record Normalizer capability beside the existing semantic mapping seam so later migrations can remain green while the old shell is removed.

**Blocked by:** 01 - Arrow batch Prepared Dataset tracer.

**Status:** complete

- [x] Normalizer metadata declares input kinds, unit kinds, tokenizer need, media capability, and required context.
- [x] Composition freezes Normalizer bindings and runtime services receive binding-owned factories.
- [x] Canonical batch fields and error semantics are defined for accepted, rejected, and terminal failures.
- [x] Existing adapter call sites can be migrated incrementally without introducing a second configuration authority.
- [x] Contract tests use Prepared Dataset lifecycle behavior rather than private row adapters.
