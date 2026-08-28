---
status: superseded
superseded_by: ADR-0059
---

> Superseded: Loader Slot and omitted-Slot-means-auto clauses superseded by ADR-0059 and ADR-0060.

# Validate configuration against the derived preparation Route

The internal Route Resolver strictly validates configuration against the derived Dataset Preparation Route instead of ignoring inapplicable fields. Source-dataset, text-token-random, and empirical-random Routes require a usable `dataset.path` plus Loader and Profile Slots, with an omitted Slot request meaning `auto`; tokenizer-random forbids a dataset path and has no Loader or Profile Slot. Every random Route requires a tokenizer, while a source-dataset Route uses one only when a selected capability requires it. Explicit Plugin bindings still validate applicability. Public `dataset.normalizer` and `dataset.builder` configuration is removed because a Profile Definition creates its Record Normalizer and canonical `unit_kind` selects the fixed WorkloadBuilder.
