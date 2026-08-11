# 06 — Window-Clipped Concurrency Statistics

**What to build:** 让用户看到每个窗口的真实实测并发，且跨越窗口边界的 Attempt 或 Session 只贡献窗口内的占用时间。

**Blocked by:** 04 — Steady and Steady-Core Windows

**Status:** resolved

- [x] successful request concurrency 使用成功 Logical Request latency 在当前窗口内的时间积分除以窗口时长。
- [x] actual in-flight concurrency 使用全部 Attempt interval 与窗口的交集时长积分。
- [x] fixed-active-sessions workload 独立报告 actual active sessions，使用 Session interval 与窗口的交集。
- [x] 跨越窗口边界的 interval 不被整段计入，也不因未完整落窗而全部丢弃。
- [x] target concurrency/active sessions 作为配置目标单独保留，不冒充实测值。
- [x] 并发指标在不适用的 workload 上显示 unavailable 或不适用，不生成误导值。

## Answer

The canonical Trial projection now publishes successful-request concurrency, all-Attempt
in-flight concurrency, and Session occupancy independently for every available report
window. Each value is the sum of interval intersections with the exact persisted window
bounds divided by that window's duration, so boundary-crossing work contributes only its
in-window time. Session occupancy is emitted only for Session workloads; target concurrency
and target active sessions remain separate overall configuration facts and are emitted only
for their applicable fixed workload.

Focused persisted-fact tests lock exact values for overall, last30s, drop-first-20%, steady,
and steady-core windows, including failed Attempts, crossing Sessions, target separation,
and request-only workload applicability. The complete Trial projection test file, Ruff,
`compileall`, and `git diff --check` pass.
