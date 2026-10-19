# Mock tokenizer

`examples/scenarios/run.py` uses this directory for mock runs. It is a whitespace
WordLevel tokenizer with a minimal chat template, committed so a fresh clone can
finish the first Run. Token counts from this fixture are not model measurements.
`--real` keeps the `tokenizer_path` in the scenario YAML.
