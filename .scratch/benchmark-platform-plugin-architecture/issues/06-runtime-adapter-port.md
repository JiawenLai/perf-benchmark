# 06 — 建立 Coordinator 到 Runtime Adapter 的稳定 port

**What to build:** 让固定 Load Execution Coordinator 通过受限 Runtime Adapter port 执行请求，同时继续拥有全部调度和事实语义。

**Blocked by:** 01 — 用现有内建路径创建冻结 Run Snapshot

**Status:** resolved

- [x] Runtime Adapter port 能表达启动、请求、流式事件、完成、错误、取消和关闭。
- [x] Adapter 不能直接修改 Coordinator 的 queue、timer、Session map、clock 或 Facts。
- [x] 现有内建 Runtime 可通过 reference adapter 运行一条完整 Trial。
- [x] port 契约有明确 capability 和错误语义。
- [x] 测试从 Coordinator seam 验证外部行为而非内部调用细节。

## Resolution evidence

Commit `736bbb3` introduces the restricted Runtime Adapter execution port and
reference adapter while leaving Permit, queue, Session, clock, and Fact
ownership in the Coordinator. `tests/test_runtime_adapter.py` covers lifecycle,
capabilities, terminal errors, cancellation, and a complete reference Trial.
