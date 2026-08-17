# 09 — 实现 headless Run Service

**What to build:** 提供一次性 headless 入口，使用完整 Run service 装配、执行、投影并以明确退出码结束。

**Blocked by:** 05 — 让官方默认能力通过 Profile 模板显式装配; 08 — 实现独立 Run worker 生命周期

**Status:** resolved

- [x] headless 能创建 Run、执行 Trial、完成 Facts 和 Result Projection。
- [x] 成功、配置失败、目标失败、工具崩溃和 incomplete Trial 有不同可观测状态/退出码。
- [x] headless 不复制 Web 专用业务逻辑。
- [x] Run Snapshot 和 provenance 可在退出后查询。
- [x] 一个最小官方 Profile 具有非网络 fake worker 集成测试。

## Resolution evidence

Commit `e0bc3f4` exposes the shared headless `RunService` boundary over the same
assembly, worker, Facts and Projection path used by Web control. Focused
coverage in `tests/test_run_service.py` and `tests/test_cli_exit_codes.py`
includes fake execution, persisted Snapshot/provenance, and distinct terminal
failure/exit semantics.
