# datasets ownership

`datasets.preparation` owns the canonical Preparation Route implementation:

```text
Dataset Resource Locator
  -> fixed Dataset Loader
  -> bounded ProfileInputBatch
  -> one Dataset Compatibility Profile
  -> Canonical Workload Records and Candidates
  -> Prepared Dataset
```

The Dataset Compatibility Profile is the only repository-external preparation slot. Dataset Presets are
Chassis-owned compile-time configuration sugar on Dataset Plugin Activation; they are not a preparation
slot and do not run during Load/Normalization. Loading, generation, workload construction, frozen
Selection, prepared workload publication, media localization and serialization are fixed modules. Load
Execution consumes the bounded feed in `application.workload_feed`; it does not reopen source data or
invoke a Profile.

The retired Reader/Normalizer/Builder pipeline and its registries are intentionally absent. New
source semantics are published as a `ProfileDefinition` entry point. New physical formats extend
the fixed loader implementation only when the existing DuckDB/PyArrow/official SDK path cannot
support them.
