# 配置参考

读懂 Run YAML、网页占位符和请求参数的作用范围。

## 配置结构

`pipeline` 选择八个 Stage。每个 Stage 的 `plugin` 和 `settings` 在启动时集中解析，插件设置拒绝未知字段。Exporter 用 `plugins` 列表配置附加导出。`application` 放应用层配置，例如主动缓存预热。

数据文件、tokenizer 等相对路径按 YAML 的位置解析。工作台场景表单中所填的数据和 tokenizer 路径按各自的服务端挂载目录解析。

## 完整示例

OpenQA 的仓库样例可配合 `uv run python examples/scenarios/mock_server.py` 跑一次小测试。配置参考列出阶段设置与注释。

[openqa-sample.yaml](../../examples/openqa-sample.yaml "预览 YAML")

[config-reference.yaml](../../examples/config-reference.yaml "预览 YAML")

## 请求字段与鉴权

CLI 配置可通过 `api_keys: [{env: PERF_TARGET_API_KEY}]` 从环境变量取凭据。工作台可以在启动任务时填写选填的 `api_key`。填写的凭据由子进程环境传入。

`request-parameters` Hook 在 `trial.before_start` 设置 Trial 请求参数。HTTP 执行准备会按协议检查字段、数据集快照冲突及输出约束。Chat/Completions 的输出上限用 `max_tokens`，Responses 用 `max_output_tokens`。

查看[Executor 契约](../plugin-runtime.md#executor)中的具体字段与优先级。

## 选择负载模型

闭环按完成情况继续发压，开环按指定时钟产生到达，多轮在同一 Session 内串行发请求。扫描与 SLO 搜索以多个 Trial 组织对照。

网页场景通过带类型的占位符生成表单。下载[当前内置模板](recipes.md)查看具体写法。
