# 07 — Validate unified cancellation distributions and capabilities

**What to build:** a Workload Activation can opt into request-level cancellation with chunk, time, or
both bounded distributions, and every impossible configuration fails before target I/O through the
canonical Definition path.

**Blocked by:** 06 — Make Benchmark Definition the sole composition authority.

**Status:** done

- [x] Omitting cancel disables cancellation; an empty cancel object fails validation.
- [x] Cancellation accepts only chunk and time bounded distributions with no mode, enabled, or probability field.
- [x] Constant distributions express fixed thresholds and all supported randomized distributions use the canonical sampler and explicit duration units.
- [x] Threshold sampling is deterministic from Global Seed, Trial, Logical Request, and Attempt context.
- [x] Only non-empty standard text/tool output events count as Output Chunks.
- [x] Chunk cancellation requires streaming and a Protocol Output Chunk capability; non-streaming requests accept time only.
- [x] All Protocol capabilities participate in preflight, and incompatible combinations fail before preparation or network I/O.
- [x] Definition, sampler, decoder, capability, CLI help, and documentation tests pass.

**Evidence:** `tests/test_response_cancellation_preflight.py` (validation, sampling, Definition
normalization, non-stream/chunk preflight, decoder emptiness), workload cancel compile coverage in
`tests/test_workload_plugins.py`, CLI help strings in `perf_benchmark/cli/direct_config.py`, and
docs/examples under `docs/configuration.md` / `docs/examples/full-*.yaml`.
