---
status: superseded
superseded_by: ADR-0094
---

# Discover Loader Plugins and auto-dispatch by locator

Physical Dataset Loading remains a Chassis-owned Module: users never select a Loader in
Activation YAML, and Profile binding stays an explicit Dataset Plugin (ADR-0060). Within
that Module, each supported physical format or Hub provider is a **Loader Plugin** the host
discovers at startup and dispatches automatically from the Resource Locator.

Local paths match exactly one installed Loader Plugin by unambiguous file suffix (or by a
single suffix present under a directory). Hub locators match by scheme (`hf://` /
`huggingface://` / `modelscope://`); an unprefixed `owner/name` locator is offered first to
the Hugging Face Loader, then may advance to ModelScope when the HF attempt is eligible to
advance. Zero or multiple local matches fail closed. Loader Plugins emit only bounded raw
`ProfileInputBatch` Arrow rows; they must not interpret dataset semantics or select a Profile.

This supersedes ADR-0059's clause that Loading has no Loader Plugin / catalog / entry-point
seam. ADR-0059's rejection of a **user-configured** `dataset.loader` Slot and of Loader-owned
semantics remains in force. ADR-0031's public Loader Slot and Activation-selected loader are
not restored.

## Considered Options

- Keep a monolithic `DatasetLoader` with internal format branches. Rejected for extensibility:
  new formats required Chassis edits despite auto-dispatch already being the UX.
- Restore Activation-selected `dataset.loader`. Rejected: operators must not configure IO;
  auto-dispatch by locator is sufficient and keeps Profile as the only dataset shape choice.
- Merge Loader Plugins into `IndependentPluginCatalog` Activations. Rejected: Loaders are not
  Run Activations; a dedicated host discovery group avoids conflating them with Dataset/Profile
  Plugins.
