# 07 — 定义跨进程 command/event 协议

**What to build:** 为 Python、Go 和其他 Runtime Adapter 提供传输无关、可测试的 typed command/event 协议。

**Blocked by:** 06 — 建立 Coordinator 到 Runtime Adapter 的稳定 port

**Status:** resolved

- [x] 协议覆盖启动、capability、health、execute、stream event、cancel、error 和 exit。
- [x] 消息包含 Run/Trial/Attempt 关联身份和稳定顺序信息。
- [x] fake 子进程可完成一个完整执行生命周期。
- [x] 协议不暴露进程内对象或数据库连接。
- [x] 未知/不兼容消息显式失败，不静默降级。

## Resolution evidence

Commit `c7fe8e6` defines transport-neutral typed commands/events with stable
Run/Trial/Attempt identity and ordering, plus strict unknown/version failure.
`tests/test_runtime_protocol.py` exercises serialization, a fake subprocess
lifecycle, cancellation, health/capabilities, terminal error and exit handling.
