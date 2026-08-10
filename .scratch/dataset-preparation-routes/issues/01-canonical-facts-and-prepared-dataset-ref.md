# 01 - Canonical Facts and PreparedDatasetRef Expand

**What to build:** Add the canonical preparation facts and minimal PreparedDatasetRef beside the legacy
dataset pipeline so one representative prepared record can be stored, reopened, and audited without
changing existing callers. This is the necessary expand step for the shared schema blast radius.

**Blocked by:** None - can start immediately.

**Status:** ready-for-agent

- [ ] Canonical records represent model input, source identity, User Key, partition facts, historical facts,
      request controls, input kind, and source order without a raw source wrapper.
- [ ] PreparedDatasetRef contains only the location and schema information needed to open a prepared result.
- [ ] Preparation Journal facts can record counts, diagnostics, and Normalization Rejections independently
      of the prepared workload records.
- [ ] Canonical serialization round-trips losslessly for representative chat, completion, embedding, rerank,
      tool, and media locator values.
- [ ] Legacy preparation and selection tests remain green because this ticket does not switch their callers.
- [ ] Tests exercise the expanded external contracts rather than private storage details.
