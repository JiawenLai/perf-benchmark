# 09 - Intent, Resolved Route, and Source CLI Migration

**What to build:** Derive and execute the internal flat Dataset Preparation Route from strict Dataset and
Generation configuration, then switch source-backed CLI and statistics workflows to DatasetPreparer.

**Blocked by:** 05 - Provider Loader Resolution Chain; 08 - Protocol Compatibility Boundary.

**Status:** ready-for-agent

- [ ] Configuration first produces short-lived Intent values and then immutable Resolved Route values with
      concrete Loader/Profile bindings only.
- [ ] Source, text-token-random, and empirical-random require a usable Dataset Resource Locator; omitted
      Loader/Profile means auto, while tokenizer-random has neither Slot.
- [ ] Empty paths, missing source and generation, retired generation names, unknown fields, and inapplicable
      settings fail with actionable migration or configuration errors.
- [ ] Route resolution validates the selected input kind, unit kind, tokenizer requirement, Profile
      capabilities, and conversation requirements before execution.
- [ ] Source-backed CLI and dataset statistics use DatasetPreparer and expose canonical preparation facts.
- [ ] Route resolution does not create a public route setting, generic DAG, nested Plugin, or live Plugin
      instance in the Resolved Route.
