# 07: Sweep Point history in the transcript

**What to build:** A Benchmark Definition Sweep runs in TUI as Chassis Sweep Points. Each Trial archives an unofficial display snapshot plus Result Projection tables into the transcript. After the last point, a compare table is built from Projection, not from unofficial AM. TUI-private sequential concurrency lists remain rejected.

**Blocked by:** 02, 03

**Status:** resolved

- [x] Multi-point Definition Sweeps execute through Headless Run Service
- [x] Each Trial's unofficial snapshot and formal tables are scrollable history
- [x] Compare table columns are Projection-backed
- [x] Composer/argv still reject comma-separated concurrency lists
