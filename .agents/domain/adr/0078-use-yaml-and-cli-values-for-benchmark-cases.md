---
status: accepted
---

# Use YAML and CLI values for Benchmark Cases

Benchmark Case files use only YAML because their nested configuration is easier to scan than TOML and one
file format keeps validation and documentation unambiguous. A YAML document supplies the baseline, advanced
`--set` path values override it, and named direct CLI values have final precedence; TOML files and compatibility
parsing are deliberately unsupported.
