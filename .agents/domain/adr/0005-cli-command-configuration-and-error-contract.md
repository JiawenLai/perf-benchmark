---
status: accepted
partial_superseded_by: ADR-0078
---

> Partial supersession: Benchmark Case **TOML** and TOML override-order clauses are superseded by ADR-0078 (YAML-only Cases). Generation-as-Plugin clauses remain partially replaced by ADR-0034/0041/0045 as noted below. Remaining CLI/error contract stands.

# CLI Command, Configuration, and Error Contract

- 状态：Accepted
- 日期：2026-08-06
- 部分取代：关于 synthetic/empirical generation 作为独立 Plugin 的决定已由 ADR 0034、0041 和 0045 取代；其余 CLI、配置与错误合同仍有效。

CLI 收敛为 `run`、`stats`、`export` 和 `sync` 四个命令。`run` 接受可选 Benchmark Case TOML、简洁的常用直接参数以及原始路径形式的 `--set`；`stats` 可复用 Case 的 dataset 语义或使用独立 dataset 参数；`export` 和 `sync` 只使用各自的 CLI 参数与结果数据库，不读取 Run Case。所有公共参数位于 subcommand 之后，CLI 单次解析且不打印启动 Logo。

非敏感配置的覆盖顺序固定为 `直接 CLI > --set（后者覆盖前者）> TOML > 模型默认值`。API key、MySQL 凭据等秘密不属于 Benchmark Case，只从明确的环境变量读取；环境变量不通配映射普通配置字段。直接 CLI 只公开稳定的高频简洁参数，复杂字段通过 canonical dotted path 的 `--set` 和 `--help-config [SECTION]` 访问；参数值和枚举值不另造 CLI 词汇。

目标服务凭据使用 `PERF_TARGET_API_KEY`；MySQL 凭据沿用 `PERF_MYSQL_HOST`、`PERF_MYSQL_PORT`、`PERF_MYSQL_USER`、`PERF_MYSQL_PASSWORD` 和 `PERF_MYSQL_DB`。Benchmark Case 或 `--set` 出现敏感字段时直接以配置错误拒绝，不提供 API key CLI 参数；secret 只在运行时注入，不能进入 Case、Run Provenance、日志或结果数据库。

`run` 默认输出人类可读的终端进度，`stats` 和 `sync` 输出 JSON，`export` 输出 artifact JSON 摘要；错误只写 stderr。统一退出码为：`0` 成功、`1` 命令执行或未知内部错误、`2` 参数/配置/输入无效、`3` benchmark 完成但 qualification 失败、`4` benchmark 未形成有效结果、`130` 用户中断。

显式 synthetic distribution 能力保留为一个独立插件，支持 constant、uniform、normal、Poisson、Zipf 和 custom；删除 `profile-generation` 命令及现有 profile-driven generation。未来从少量源数据提取经验分布并生成数据的能力作为独立 Empirical Generation Plugin，不通过 CLI 生成中间 profile 文件。删除当前无需求的 `run-plan`，不保留旧命令 alias。

这组边界拒绝了全 Schema 自动注册数百个 CLI option、把所有 subcommand 强行绑定到完整 Run Case、以及把经验分布生成继续耦合进 explicit synthetic plugin；代价是需要维护一份小的常用 CLI 映射和独立的命令错误适配，但保留了可复现配置、帮助可读性和未来插件替换边界。
