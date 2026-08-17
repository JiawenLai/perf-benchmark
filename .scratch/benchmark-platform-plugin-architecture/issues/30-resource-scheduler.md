# 30 — 实现单机多 Run Resource Scheduler

**What to build:** Web 可以排队或并行执行多个 Run，并按 CPU/GPU/端口/目标资源隔离 worker。

**Blocked by:** 08 — 实现独立 Run worker 生命周期; 10 — 实现 Web 控制面的 Run API

**Status:** resolved

- [x] Run 可声明资源需求并进入 queued/running/completed/failed 状态。
- [x] GPU、端口、目标并发和 worker 数量配额得到强制隔离。
- [x] 资源不足时等待，不修改 Run Snapshot 或执行语义。
- [x] 取消、失败和完成都释放资源。
- [x] 两个并行 Run 的 Facts、WAL、日志和临时文件互不混淆。

## Resolution evidence

Commit `fd69f75` adds FIFO `ResourceScheduler` admission with immutable
per-Run requests and CPU/GPU-ID/port/target-concurrency/worker quotas.
`tests/test_run_control.py` covers queueing, exclusive allocation, cancellation,
failure/completion release, and isolated concurrent Run state.
