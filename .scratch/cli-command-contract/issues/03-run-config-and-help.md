# 03 — 简化 Run 配置入口与帮助

**What to build:** 让 benchmark operator 能用纯 CLI、Benchmark Case TOML 或二者组合启动 `run`，同时获得简洁的普通帮助和可检索的完整配置字段帮助。

**Blocked by:** 02 — 建立统一的四命令 CLI 外壳

**Status:** resolved

- [x] `run --config` 保持可选，纯 CLI 能构造所有现有 workload/plugin 组合所需的 Benchmark Case。
- [x] 常用 target、dataset、workload、results 和 metadata 字段只暴露一套简洁直接参数，不再为全 Schema 自动注册 option。
- [x] 所有非敏感高级字段可通过 canonical dotted path 的 `--set PATH=VALUE` 配置。
- [x] 覆盖顺序固定为直接参数、后出现的 `--set`、先出现的 `--set`、TOML、模型默认值。
- [x] TOML 相对路径基于 Case 文件目录，纯 CLI 相对路径基于当前工作目录。
- [x] 布尔参数使用成对开关，enum 参数直接使用配置模型的 canonical values。
- [x] `run --help` 保持短而完整，`run --help-config [SECTION]` 展示字段路径、类型、默认/必填、约束和直接参数映射。
- [x] 无效 help section 或最终配置返回清晰的配置/输入错误，不访问目标服务。

## Answer

已实现可选 TOML、简洁直接参数、canonical `--set` 与 section-filtered `--help-config`。
