# 综合改进实施状态

日期：2026-09-15。五阶段功能已接入现有运行路径；功能回归与真实服务性能验收分别记录。

| 范围 | 已实现的闭环 | 验证边界 |
| --- | --- | --- |
| 可信容量 | Metrics 基于冻结要求、实际发压窗口、压力、样本与调度事实产生唯一有效性判定；Scheduler 消费判定；有效 SLO 失败样本保留在重复统计；探测与复测分组；条件差异与回归阈值 | 本地事实、SQLite、搜索及报告测试通过；真实服务容量数值未验收 |
| 生产回放 | 六来源 timeline；AgentX WEKA causal 重建、完整图选择、分支串行校验、整图原子预留、启动/完成边、取消与覆盖记录；Gamma/ramp、绝对时间线 | 本地 HTTP + Go + SQLite 验证 fork/join、启动重叠、前驱失败和取消；不是官方全量 trace 的性能验收 |
| 协议 | Completions 固定输出目标与实测 usage 分离并校验；Responses 文本/工具事件与部分终态；Embeddings 浮点向量校验；固定 /v1/rerank | 插件、分片/错误/取消测试与本地协议 E2E 通过；实际部署协议能力仍须探测 |
| 质量及实验 | EvalScope 指定指标与身份关联；窄 Trial 准备入口；应用层能力检查、独立预热、缓存清理确认；串行实验、新 Run/SQLite、故障停止 | 准备失败阻止正式测量，重复重新准备；真实 vLLM/SGLang 缓存接口未现场验收 |
| 分析与交互 | Metrics 跨 Run 比较；Console/HTML 的容量、条件、重复、质量、图覆盖；aiohttp Web 与 Rich TUI 复用控制/查询；已有 YAML 启动、取消、分页与请求/分支下钻 | SQLite/HTTP 测试通过；浏览器实际完成启动、结果查看及 103 条请求的 50/50/3 分页；TUI 命令入口复用同一 API |

## 架构与兼容边界

仍为八 Stage、Run → Trial → Session → Turn、临时 BlobStore、有界队列和公共 Go HTTP。
SQLite 是唯一权威 Run 结果；比较报告由 Metrics/ResultReader 派生。没有新增来源内容指纹、
持久化准备包、独立实验状态数据库、服务编排、真实工具执行或正文跨分支继承。

公共新增职责计入核心，未移动既有公共代码或调整分类来规避门槛。SQLite artifact schema 为 **14**，
measurement contract 为 **standard-window-v8**；旧文件直接拒绝，不执行 migration。
工具执行状态与请求终态分开保存：请求失败可以是有效的 SLO 失败证据，工具故障不能建立容量边界。
质量关联独立于负载有效性，不能用旧评测为不匹配的模型或 Trial 参数背书。

## 功能验证

- `uv lock --check` 通过。
- 完整 `uv run pytest -q`：**956 passed、13 skipped，425.56 秒**。
  跳过项为需要显式环境的真实服务、真实数据、Observation 栈和性能验收。
- 随后修复了结果服务对冻结容量定义的序列化，补充因果资格时间点展示和实验引用预检；专项回归连同核心规模共 48 项通过；关闭 DuckDB 控制台进度输出后的 Metrics 50 项通过。完整回归之后新增的 HTTP 跨 Run 比较与显式 serving 验收入口复核为 28 passed、1 skipped（缺少实际 serving 配置）。
- `go test -race`：`runtime/goprocess` 及 Chat、Completions、Responses、Embeddings、Rerank 六个包通过。
- Pyrefly：0 errors（提示从既有 pyrightconfig.json 导入配置）；本次生产代码及新增测试的 Ruff 通过。
- 核心 **9,606 行**，距 10,000 行硬门槛剩余 **394 行**；相对 HEAD 增加 547 行。
- 未自动 commit 或 push。

## 性能与外部验收

客户端 C1000 首次矩阵出现一次准备握手超时，以及多轮和通知路径的调度落后/压力不足。
随后同配置的完整复测 **18/18 次通过既有客户端门槛**；通知无丢失，但正式窗口最大接收延迟仍约 208–236 ms。
偶发握手超时根因和严格 DAG 通知长尾仍未验收合格。首次失败、全部重复及资源对照均保留在
[客户端验收记录](remaining-plan-validation.md)，不选取最好一次，不放宽门槛。
本地默认端口未发现可用的 vLLM/SGLang 服务，真实服务 E2E、TLS、连接复用、不同正文大小、
输出事件密度及多轮/DAG 的完整生产性能矩阵仍为**未验收**。本地 HTTP fixture 只证明客户端路径和语义，
不能替代这些验收项。

## 使用入口

- 回放与限制：`production-traces.md`、`examples/trace-causal.yaml`。
- 容量语义：`sweep-slo.md`、`examples/openqa-slo.yaml`。
- 业务协议：`examples/openai-responses.yaml`、`examples/openai-embeddings.yaml`、`examples/rerank.yaml`。
- 质量、准备、实验、比较与 Web/TUI：`experiments-and-control.md`。
- 公共契约与取消语义：`plugin-runtime.md`；核心规模：`code-size.md`。
