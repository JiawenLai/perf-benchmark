---
status: accepted
---

# Make Dataset Loading a fixed Module

Dataset Loading is one fixed deep Module rather than a configurable or repository-external Loader Plugin
Slot. It owns the Local, HuggingFace, and ModelScope resolution chain and uses DuckDB, PyArrow, openpyxl, and
Provider SDKs for the formats they support, returning bounded Arrow batches plus provenance. Dataset schema
variation remains in the genuine Profile Plugin seam. This supersedes the Loader Slot, Loader catalog,
entry-point discovery, and `dataset.loader` configuration introduced by ADR-0031 and referenced by later
dataset-route ADRs.
