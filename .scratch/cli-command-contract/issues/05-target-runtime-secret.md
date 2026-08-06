# 05 — 隔离目标服务 Runtime Secret

**What to build:** 让 operator 只能通过 `PERF_TARGET_API_KEY` 向目标服务提供凭据，同时保证该 secret 只在运行边界存在，不进入可复现事实或用户可见输出。

**Blocked by:** 03 — 简化 Run 配置入口与帮助

**Status:** resolved

- [x] `PERF_TARGET_API_KEY` 能被模型 preflight、server diagnostics 和 protocol request 正确使用。
- [x] Benchmark Case 中出现 target API key 字段时以配置错误拒绝。
- [x] `--set` 中出现 target API key 路径时以配置错误拒绝，CLI 不暴露 API-key direct option。
- [x] API key 不进入 effective Benchmark Case、Run Provenance、Plugin manifest、SQLite 事实或报告。
- [x] API key 不出现在正常日志、debug 日志、错误摘要或 traceback 文本中。
- [x] 没有设置 API key 时，无鉴权目标仍保持当前工作方式。

## Answer

`PERF_TARGET_API_KEY` 仅在 application 运行边界解析并显式传入 preflight、protocol 和 diagnostics。
