# 07 — Validate unified cancellation distributions and capabilities

**What to build:** a Workload Activation can opt into request-level cancellation with chunk, time, or
both bounded distributions, and every impossible configuration fails before target I/O through the
canonical Definition path.

**Blocked by:** 06 — Make Benchmark Definition the sole composition authority.

**Status:** ready-for-agent

- [ ] Omitting cancel disables cancellation; an empty cancel object fails validation.
- [ ] Cancellation accepts only chunk and time bounded distributions with no mode, enabled, or probability field.
- [ ] Constant distributions express fixed thresholds and all supported randomized distributions use the canonical sampler and explicit duration units.
- [ ] Threshold sampling is deterministic from Global Seed, Trial, Logical Request, and Attempt context.
- [ ] Only non-empty standard text/tool output events count as Output Chunks.
- [ ] Chunk cancellation requires streaming and a Protocol Output Chunk capability; non-streaming requests accept time only.
- [ ] All official Protocol capabilities participate in preflight, and incompatible combinations fail before preparation or network I/O.
- [ ] Definition, sampler, decoder, capability, CLI help, and documentation tests pass.
