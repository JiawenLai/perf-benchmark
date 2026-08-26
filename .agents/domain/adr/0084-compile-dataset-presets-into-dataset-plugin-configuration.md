# Compile Dataset Presets into Dataset Plugin Configuration

Named corpora are not Dataset Plugins and not Dataset Compatibility Profiles. A Dataset Preset is
Chassis-owned configuration sugar: a code-defined catalog entry that fills omitted `path` and
`profile` on a Dataset Plugin Activation while compiling `DatasetConfig`, before any source I/O.
Explicit `path` and `profile` override the Preset. Catalog presence never activates a Run, YAML is
not an authoritative registry, and v1 does not add a Preset entry-point group because there is only
one publisher.

## Considered Options

- One Dataset Plugin per named corpus. Rejected: shallow Activations, wrong cardinality, and it
  confuses a format family with dataset identity.
- Treat Profile identity as the corpus name. Rejected: a Profile is a schema interpretation
  (CONTEXT _Avoid_: Dataset identity).
- Expand Presets during Dataset Load/Normalization. Rejected: compile must freeze `DatasetConfig`
  without I/O; Preparation consumes the frozen binding.
