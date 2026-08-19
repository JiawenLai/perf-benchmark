# 01 — 建立 API Key Set 与 round-robin 请求认证

**What to build:** 支持单值或逗号分隔的 API Key Set，并在一次 Run 内按全局逻辑请求序号通过 `round-robin` 选择 Key，重试复用原 Key，最终通过协议请求 Middleware 生成 Bearer Authorization。Run 启动时冻结配置，所有 Worker 共享；`extra_headers` 完全自定义，有 Key 时动态 Authorization 覆盖静态同名头，无 Key 时保留静态 Authorization。

**Blocked by:** None — can start immediately.

**Status:** ready-for-agent

- [ ] `PERF_TARGET_API_KEY` 与 `PERF_TARGET_API_KEYS` 互斥；列表按逗号切分并 trim，空项、重复项、控制字符和非法组合在网络 I/O 前失败且不回显 Key。
- [ ] `api_key_strategy` 支持 `round-robin` 且默认为该值；按 Run/Protocol 实例从逻辑请求序号 0 开始分配，重试复用原槽位。
- [ ] Run 启动时冻结 API Key Set 和选择器状态，所有 Worker 使用同一份冻结配置。
- [ ] 有 Key 时生成的 `Authorization: Bearer <key>` 覆盖静态同名头；无 Key 时不生成 Authorization 并保留用户自定义头。
- [ ] `extra_headers` 允许任意用户自定义头，现有认证头限制被移除或调整为上述优先级规则。
- [ ] 为配置、选择、请求头和重试 affinity 增加外部行为测试，并更新用户文档。
