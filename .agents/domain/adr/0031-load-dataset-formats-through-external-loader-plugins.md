---
status: superseded
superseded_by: ADR-0059
---

> Superseded: Loader Plugin Slot replaced by fixed Dataset Loading Module.

# Load dataset sources through external Loader Plugins

The Loader Slot accepts built-in or repository-external Loader Plugins discovered through a dedicated Python entry-point group separate from Dataset Compatibility Profiles. Each code-defined Loader publishes identity, version, strict settings, source-detection facts, physical capabilities, and a factory that accepts a Resource Locator and returns bounded or memory-mapped Arrow batches together with resolved local Artifact and Provider provenance. Local, HuggingFace SDK, and ModelScope SDK Loaders satisfy this same end-to-end interface; SDK Loaders may use an existing local cache or download when absent, so acquisition remains an internal Loader module rather than another public Slot. The host owns automatic resolution, direct binding, cancellation, memory and byte limits, catalog freezing, and provenance, while a Loader cannot interpret dataset semantics, call a Profile, or emit workload units. Once a source is recognized, an acquisition, integrity, or read failure is terminal rather than a reason to try another implementation.
