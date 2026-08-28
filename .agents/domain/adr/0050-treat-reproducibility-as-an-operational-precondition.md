---
status: superseded
superseded_by: ADR-0052
---
# Treat reproducibility as an operational precondition

Dataset and generation preparation do not create a Generation Source Manifest, central Dataset Manifest, Preparation Fingerprint, resolved lockfile, or equivalent proof object. Reproduction requires the same startup configuration, dataset, installed program and dependencies, and global seed; the system makes deterministic algorithms and ordinal-stable parallel generation honor those inputs but does not prove that the dataset, Plugins, tokenizer, code, or environment are unchanged. PreparedDatasetRef locates the prepared result, while counts, Normalization Rejections, diagnostics, and Run Provenance remain independent facts rather than fields of a replacement manifest.
