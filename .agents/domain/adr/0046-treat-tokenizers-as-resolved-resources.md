---
status: superseded
superseded_by: ADR-0095
---

# Treat tokenizers as resolved resources rather than Plugins

A Dataset Preparation Route carries a Resolved Tokenizer resource dependency when its capabilities require one; tokenizer model assets and local, HuggingFace, ModelScope, or bundled acquisition origins do not occupy a Plugin Slot. The resolved resource exposes the fixed runtime's batch encode and decode interface, resolved snapshot, backend version, and concurrency capabilities needed during deterministic generation. These are execution and diagnostic facts, not inputs to a preparation fingerprint. A Tokenizer Runtime Slot is deferred until at least two genuinely different, user-selectable or repository-external runtime Adapters such as Transformers and Tiktoken must satisfy the same seam.
