# 06 — 隔离 MySQL Runtime Secrets

**What to build:** 让 Result Sink 和独立 `sync` 只从 `PERF_MYSQL_*` 获取连接凭据，使远端投递可以重试，同时不把数据库秘密放进 Benchmark Case 或审计事实。

**Blocked by:** 03 — 简化 Run 配置入口与帮助

**Status:** resolved

- [x] MySQL host、port、user、password 和 database 从已接受的 `PERF_MYSQL_*` 名称读取。
- [x] Benchmark Case 只能选择 MySQL Result Sink，不接受连接凭据字段。
- [x] `--set` 或直接 CLI 尝试提供 MySQL secret 时以配置错误拒绝。
- [x] Run 后 Result Sink preflight/delivery 使用 Runtime Secrets，且 outbox 重试语义保持不变。
- [x] `sync --db-file` 和 `sync --db-dir` 使用同一 secret 解析边界。
- [x] MySQL password 和其他连接秘密不进入 Run Provenance、Plugin manifest、SQLite payload、日志或报告。
- [x] 缺失或无效环境变量产生清晰的同步/运行错误，不回退到硬编码远程凭据。

## Answer

Benchmark Case 只选择 MySQL sink；连接凭据由 `RemoteSyncConfig.from_environment()` 在 run/sync 边界解析。
