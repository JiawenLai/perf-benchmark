# 02 — 建立统一的四命令 CLI 外壳

**What to build:** 为用户提供一个单次解析、无启动噪声的 CLI，顶层只包含 `run`、`stats`、`export` 和 `sync`，所有执行相关公共参数都位于 subcommand 后。

**Blocked by:** 01 — 退役 Run Plan 与 profile-driven generation

**Status:** resolved

- [x] 顶层帮助只列出 `run`、`stats`、`export` 和 `sync`，`sync-remote` 不再可用。
- [x] `--version` 和顶层/子命令 `--help` 不打印 Logo，输出可直接用于 shell 和 CI。
- [x] `--debug`、`--log-file`、`--log-max-bytes` 和 `--log-backup-count` 在每个 subcommand 后均可使用。
- [x] 入口只执行一次正式参数解析，不再预解析日志参数或改写全局 argv。
- [x] 文件日志、轮转、`PERF_LOG_DIR` 默认路径和 debug 日志级别保持可验证行为。
- [x] CLI shell 的行为由最高层 command-dispatch 测试覆盖，未调用真实目标服务。

## Answer

已建立四命令、单次解析、无 Logo 的 CLI shell，日志参数统一位于 subcommand 后。
