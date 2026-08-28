---
status: superseded
superseded_by: ADR-0060
---

> Superseded: auto Loader/Profile binding and Detection resolver superseded; explicit bindings remain.

# Resolve automatic bindings before filling plugin slots

Loader and Dataset Compatibility Profile Slots accept either an explicit concrete binding or an `auto` binding request, but Detection is a resolver rather than a Plugin occupying the target Slot. A Loader resolver uses bounded Dataset Artifact evidence to freeze a concrete Loader before Arrow data is read, while Profile Detection uses a bounded Arrow probe to freeze a concrete Profile; only those concrete bindings appear in the executable component graph and provenance. This preserves the convenient "smart adapter" configuration model without nesting Plugins, obscuring capabilities and versions, or making resolution and execution share incompatible interfaces; a separately replaceable Resolver Slot will be introduced only if multiple genuine resolution policies emerge.
