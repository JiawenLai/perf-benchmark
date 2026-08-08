# 24 — Frozen Allocation Closed-loop Load Execution

**What to build:** 用户可以让 closed-loop Load Execution 只消费冻结的 Prepared Workload Allocation，并在所有事实 durable 后得到成功 Run。

**Blocked by:** 23 — Trial Allocation and Pool Exhaustion

**Status:** resolved

- [x] Workload Feed 只打开 Prepared Workload 和冻结 rank ranges，不重新读取 Dataset、Selection 或 source payload。
- [x] closed-loop scheduler 只按 concurrency 补位，不用 `request_rate = inf` 伪造该语义。
- [x] Protocol、headers、auth、serialization 和最终 wire body 在 dispatch/runtime context 生成，runtime credentials 不进入准备 artifact。
- [x] Load Execution 在成功前停止 admission、完成 Request/Attempt 终态、关闭 Feed/streams、排空 fact queue 并持久化 Trial/Run 状态。
- [x] fact ingestion、feed、protocol、cancellation、drain 和 cleanup failure 都产生脱敏诊断并使 Run 正确失败。
- [x] fake target 的端到端测试验证 warmup/measured 生命周期和 cycle occurrence。

## Answer

Closed-loop execution now opens only the immutable Parquet Prepared Workload through
`ParquetWorkloadFeed`; frozen rank windows are queried with bounded DuckDB readers and conversation
turns are fetched lazily from the same artifact. Phase execution and supply calibration use this feed,
while protocol encoding and runtime credentials remain at dispatch time. Existing LoadExecutor terminal
and fact-ingestion lifecycle gates remain authoritative.

Verification: canonical, Parquet, allocation, feed-engine, and load-engine focused checks pass where the
fixture uses the new Prepared Dataset contract; Ruff, compileall, and diff checks pass.
