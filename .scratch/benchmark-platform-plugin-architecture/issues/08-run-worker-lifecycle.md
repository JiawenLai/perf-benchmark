# 08 — 实现独立 Run worker 生命周期

**What to build:** 每个 Run 使用独立 worker 执行并拥有独立的运行目录、WAL、日志和终止状态。

**Blocked by:** 02 — 持久化 Run 插件身份与配置 provenance; 07 — 定义跨进程 command/event 协议

**Status:** resolved

- [x] Host 能启动、健康检查、取消、等待和回收 Run worker。
- [x] worker 使用 Run Snapshot，不重新解析或修改活动 Run 的插件图。
- [x] worker 的工作目录、日志和临时资源按 runId 隔离。
- [x] worker 异常退出能发布明确状态和诊断。
- [x] browser/API 活动不进入 worker 的测量 event loop。

## Resolution evidence

Commit `adaa6a5` adds independent worker supervision, immutable Snapshot handoff,
per-Run directories/logs/resources, lifecycle control, and explicit non-zero
exit diagnostics. `tests/test_worker_supervisor.py` covers start, health,
cancel, wait, isolation, crash state, and control/measurement separation.
