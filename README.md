# perf-benchmark

This repository is the blueprint-driven rewrite of the original performance
benchmark tool. The implementation is developed test-first and keeps dataset
memory bounded through streaming readers, disk-backed preparation and bounded
runtime cursors.

The normative design is in `docs/implementation_blueprint.md`.

