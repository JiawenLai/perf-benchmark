# 08 — 统一 CLI 错误与退出码契约

**What to build:** 为所有命令提供一致、可脚本化的错误分类和退出码，同时保留 benchmark qualification 与执行失败之间的领域区别。

**Blocked by:** 03 — 简化 Run 配置入口与帮助; 04 — 统一 Dataset Statistics 配置语义; 05 — 隔离目标服务 Runtime Secret; 06 — 隔离 MySQL Runtime Secrets; 07 — 统一离线命令的机器可读输出

**Status:** resolved

- [x] 所有命令共享稳定退出码：成功 0、命令/未知错误 1、参数/配置/输入错误 2、qualification 失败 3、无有效 benchmark 结果 4、用户中断 130。
- [x] 退出码 3 和 4 只由 `run` 返回，且分别表示有效 benchmark 未通过 qualification 与未形成有效结果。
- [x] argparse、TOML、`--set`、配置约束和明确输入前置条件错误返回 2。
- [x] `stats`、`export` 和 `sync` 的执行或外部系统失败返回 1，部分 sync 失败仍输出可审计统计。
- [x] CLI 不再把所有 `ValueError` 归类为用户错误，handler 不使用带消息的 `SystemExit` 表达业务失败。
- [x] 预期错误仅在 stderr 输出统一摘要；未知异常默认返回 1 并写日志，debug 模式在终端提供 traceback。
- [x] 完整相关测试、架构图、命令参考、配置文档、Docker/Helm 示例和代码量门禁通过。

## Answer

命令输入错误与未知/执行错误已分离，并保留 `run` 的 qualification 和无有效结果退出码。
