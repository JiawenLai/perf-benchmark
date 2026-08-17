# 10 — 实现 Web 控制面的 Run API

**What to build:** 为 Web 控制面提供创建、查询、取消和列出 Run 的 typed API，所有执行交给共享 Run Service。

**Blocked by:** 09 — 实现 headless Run Service

**Status:** resolved

- [x] API 支持创建 Run、查询 Run/Trial 状态、取消 Run 和列出历史 Run。
- [x] API 使用 Host API contract，不暴露数据库内部结构。
- [x] API 不在 Web event loop 中执行 Load Execution。
- [x] 非法 Profile/插件配置在创建 Run 时明确返回诊断。
- [x] API 行为与 headless Run Service 使用相同状态和事实。

## Resolution evidence

Commit `2248ed0` adds the transport-neutral `RunControlService` used by the Web
API, delegating execution to the shared `RunService`/worker boundary.
`tests/test_run_control.py`, `tests/test_run_service.py`, and
`tests/test_web_dashboard.py` cover create/get/list/cancel, validation errors,
stable Host DTOs, background execution, and shared persisted state.
