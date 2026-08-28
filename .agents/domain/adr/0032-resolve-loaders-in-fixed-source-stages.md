---
status: superseded
superseded_by: ADR-0059
---

> Superseded: Loader Plugin resolution stages replaced by fixed Module provider chain.

# Resolve Loaders in fixed source stages

Automatic Loader resolution uses the fixed Local, HuggingFace, then ModelScope stages rather than a global best-match score or Plugin priority. An explicit or existing local resource is terminal if invalid; for an unresolved `namespace/name`, only Provider `not-found` or `unavailable` advances to the next stage, while recognition followed by acquisition, integrity, or read failure terminates. Multiple applicable Loader Plugins within one stage produce an ambiguity error requiring an explicit binding, and external Plugins cannot reorder stages or claim precedence numerically. An explicit Loader binding bypasses automatic resolution but must still validate applicability.
