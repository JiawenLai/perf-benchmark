# 04 - DatasetPreparer Source Route

**What to build:** Run a source dataset from a resolved local Loader and OpenAI Messages Profile through one
chassis-owned DatasetPreparer, canonical sink, preparation journal, and PreparedDatasetRef, while providing
a compatibility bridge for callers that still use the old pipeline.

**Blocked by:** 03 - OpenAI Messages Profile Definition.

**Status:** ready-for-agent

- [ ] DatasetPreparer accepts resolved preparation intent and executes a flat source Route without exposing
      Reader/Normalizer/Builder assembly to callers.
- [ ] The Loader reads physical data and the Profile normalizes it exactly once into canonical batches.
- [ ] No raw source wrapper, source field path, or Profile/Normalizer object is present in published canonical
      records or the reopened Prepared Dataset.
- [ ] The Preparation Journal records detection facts, Normalization Rejections, counts, and diagnostics
      independently from workload records.
- [ ] Partial staging is rolled back and only a complete PreparedDatasetRef is published atomically.
- [ ] Existing source behavior remains available through the compatibility bridge and the new route has
      focused end-to-end tests.
