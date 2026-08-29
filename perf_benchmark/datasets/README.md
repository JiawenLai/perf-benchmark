# datasets ownership

`datasets.preparation` owns the canonical Preparation Route implementation:

```text
Dataset Resource Locator
  -> fixed Dataset Loader
  -> bounded ProfileInputBatch
  -> one Dataset Provider
  -> Canonical Workload Records and Candidates
  -> Prepared Dataset
```

The compiled Dataset Plugin provides the only repository-external preparation behavior. Loading, generation, workload construction, frozen
Selection, prepared workload publication, media localization and serialization are fixed modules. Load
Execution consumes the bounded feed in `application.workload_feed`; it does not reopen source data or
perform a second plugin lookup.

The retired Reader/Normalizer/Builder pipeline and its registries are intentionally absent. New
source semantics are supplied directly by the compiled Dataset Plugin provider. New physical formats extend
the fixed loader implementation only when the existing DuckDB/PyArrow/official SDK path cannot
support them.
