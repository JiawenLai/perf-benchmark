---
status: accepted
---

> ADR-0094 replaces Activation and family abstract-base terminology with a configured `PluginInstance` created
> from one `PluginSpec`. Dataset shape selection and the no-I/O factory boundary remain in force.

# Bind Dataset Shape on Dataset Plugin Activation

Dataset Plugin Activation selects one Dataset Compatibility Profile by Plugin identity
(for example `gsm8k-dataset`, `openai-messages-dataset`). The factory freezes `path`,
optional Hub `split`, and any Profile-owned `settings` into Chassis `DatasetConfig`
before any source I/O. Preparation consumes that binding; the fixed loader never
re-reads Activation YAML. Built-in identities are one Plugin per Profile shape.
Each identity lives in its own package under `plugins/dataset/` and subclasses the
Dataset family abstract class (ADR-0092). The factory still does not read sources
or run normalization.

Physical IO formats (jsonl, csv, xlsx, parquet, directory, Hub) are not Activation
Plugins and are not user-selected. Dataset Loading is the fixed Module from ADR-0059:
it resolves Local vs Hugging Face vs ModelScope from the Resource Locator and decodes
supported formats automatically. `dataset.format` is not part of the public Activation
schema.

`split` defaults to `train`, applies only when the locator resolves to a remote Hub
dataset through the official Hugging Face or ModelScope SDK, and is ignored for local
file or directory sources. Source-backed Activations require `path`; the Profile
identity comes from the Plugin id, not a separate `profile` field.

Hub Resource Locators accept `owner/name`, `hf://owner/name`, `huggingface://owner/name`,
or `modelscope://owner/name`. An optional `@revision` suffix may pin a requested
revision; omitting it uses the provider default. When a revision is configured it is
recorded in provenance; when omitted, `resolved_revision` may be absent.

Source-free generation uses `generated-dataset` (no `path`, no Profile). Temporary
field remapping uses `field-map-dataset` with explicit settings; stable shapes get
dedicated Dataset Plugins.

Dataset Presets and the generic `jsonl-dataset` + `profile:` string entry are retired.

## Considered Options

- Dataset Preset catalog filling omitted `path` or Profile. Rejected: redundant nickname
  layer; Plugin identity is the Profile binding.
- Keep `jsonl-dataset` plus user `profile:` string. Rejected: confuses IO format with
  schema adaptation and duplicates the Profile Plugin seam.
- Require every Hub locator to pin an immutable `@revision`. Rejected: operators commonly
  want the provider default; pin remains optional for reproducibility when needed.
- Auto-infer Hub split when exactly one value exists. Deferred: an explicit default is
  sufficient for v1.
- Encode split inside the path locator string. Rejected: split is a Hub variant axis, not
  part of repository identity or revision.
- Expand bindings during Dataset Load/Normalization. Rejected: compile must freeze
  `DatasetConfig` without I/O.
