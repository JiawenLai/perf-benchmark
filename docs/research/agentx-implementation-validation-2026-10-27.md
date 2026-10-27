# AgentX 能力补齐与验证

本文保留该次交付的实现与测试快照。其中 v2 completion 准备格式已由后续 v3 Chat 重建替换，
当前正文、分支等待、配置及官方数据验收见[1.0.7 对齐记录](agentx-1.0.7-alignment-validation-2026-10-27.md)。

日期：2026-10-27。实现基于 `e36eab999ecb0c298af348091e0a20719f165bed`，
方法参考固定官方版本 `agentx-v1.0.7`（`0f885254c30522e58b601848ca70d5bed1662694`）。
提交 PR 前已同步主分支 `815a2aecb0c5aa5b39d308c81339411377cf5140`，保留新增 Normalization 与 Chat SSE 错误处理；
注册表合并后的 62 项数量与导入顺序通过行为测试。

## 交付范围

本次落实[修改前的选择性合入评估](agentx-integration-impact-2026-10-26.md)：修正有限源回放准确性，
增加独立的整树稳态回放和 t* 预热交接，并提供单独的 AgentX 派生指标。
现有通用 ITL、TPOT、吞吐和 TrialValidity 没有改定义。所有变更在独立工作区完成，真实后端验证按约定保留。

| 能力 | 当前实现与证据 |
| --- | --- |
| 源记录与因果图 | 保留 `n` / `s` 模型请求，恢复上下文链、跨链完成约束和 SPAWN/JOIN；源路径、时间、未知时长和推断依据分开记录。子任务首请求偏移不会被丢弃。 |
| 零输出记录 | 制品 v2 分别保存 `source_output_tokens` 和 `requested_output_tokens`。AgentX 源 `out=0` 保留 reference 0，按官方最小输出规则发送 1，并保存调整原因；HTTP→SQLite 验证实际 usage 独立。 |
| 确定性正文 | 以 seed、稳定根身份、hash ID、块长度派生随机流；不同 worker、队列、缓存命中和访问次序保持一致。已有锁定版本的 `ring` / `rand_chacha` 成为直接 Rust 依赖，没有另写随机算法。 |
| Tokenizer | 删除 Qwen 专属 ID 限制，验证稳定特殊边界及完整请求的精确重编码长度。测试覆盖真实 Qwen 和本地非 Qwen ByteLevel tokenizer，不能扩展为任意 tokenizer 保证。 |
| 整树稳态回放 | 新 `agentx-replay` Scheduler 按整树 lane 调度，HTTP 并发独立受限；整树结束才补位。执行图、节点、分支与依赖身份每轮重建，源身份保留，路由状态随整图清理。 |
| 缓存作用域 | `cache_isolation` 可选 none、salt、first_turn_prefix；AgentX 示例默认 marker。同一重放树的全部分支及 t* warmup/profiling 共享所选作用域，新的树重放和 Trial 更换。真实后端隔离效果仍未验证。 |
| t* 与预热 | 不可变快照保留 primer、活跃/等待链和未来分支；统一 primer 时钟、每 lane 配额、全局屏障，同一 runtime 交接。额外预热只发送 1 token，源 reference 不变。 |
| 阶段事实与指标 | `AttemptPlan.phase` 经 Engine 成为可靠的 Attempt/Turn 请求事实。`agentx_profiling` 只统计 profiling 请求，包含 drain；warmup 仍保存并留在通用统计中。 |
| 停止与异常 | 正常时长结束不再把完成的多 Turn Session 误标为取消。超时和预热失败保存失败事实；取消与资源释放保持原有公共生命周期约束。 |

公共 graph snapshot、causal 执行与 sticky 路由均计入核心；独立离线链恢复计入 corpus。
未增加 Stage、领域层级、并行结果存储或新的 Python 依赖。
正式解析、依赖关系、token 数和提交资格均采用确定规则，没有使用 TypeSafe 智能判断替代正式事实。

## 关键行为验收

- 原本交错的独立上下文链不再被错误串行；嵌套子任务的启动偏移及 JOIN 依赖保留。
- 相同 seed 的 hash 内容在不同 worker / queue / cache 次序下相同，完整共享块前缀一致；长度不足或预算超限明确失败。
- lane 不会在父分支先结束时提前补位；循环无执行身份冲突，路由与图状态按生命周期释放。
- 全局交接保留不同链相对于 t* 的时间差。已在 warmup 中启动、仍受其他 gate 阻塞的子任务也正确交接；回归固定父请求 20 ms、peer 25 ms、child 30 ms，验证正式阶段 child 的源偏移为 5 ms，且仍等待 peer 完成。
- 真实 HTTP→Engine→SQLite 测试覆盖完整树循环、快照 primer、预热预算、正式 phase、两种缓存策略的树内共享和新树隔离，以及独立指标。
- marker 在 Chat、Responses 和 Completions 的首条有效用户文本前插入；snapshot、recorded/live 和重试均保持一次插入。原始正文及 reference/input 源计数不改写，正文字节数及已知文本字符数反映实际发送内容。
- marker 的 JSON 定位复用 `serde_json` 的借用解析，在后台线程释放 GIL 执行；正文仍由 mmap 分段引用。首条用户消息缺少文本时明确失败，不跳到后续消息。Completions/Responses 在正文构建后的事实校验失败时也释放全部视图，保留异常对象仍可关闭 BlobStore。
- 超时发生在请求已经进入服务端但仍未响应时；HTTP 500 发生时另一分支确定在飞。两者均验证 Run/Trial 失败、事实保留及无错误的 profiling 结果。
- 8 个额外预热请求跨 3 个重放图补足配额后才进入正式阶段；每个正文和 runtime 只关闭一次，原生在途请求与后台资源归零。

## 验证记录

- `uv lock --check`：通过。
- Rust workspace：debug / release 测试、`cargo fmt --all --check`、`cargo clippy --workspace --all-targets --locked -- -D warnings` 均通过。
- AgentX HTTP/Engine 端到端文件：7 项通过，无 warning。
- marker 专项：73 项通过，无 warning；配置、画像、作用域、失败释放及不含正文的错误消息均覆盖。
- 快照预热策略文件：13 项通过，无 warning。
- 新示例的八个 Stage 配置全部解析通过；`git diff --check` 通过。
- 最终完整 Python 回归（启用现有 observation / production-traces 依赖及本地官方样本）：
  **2,871 passed、16 skipped、2 deselected，600.90 秒，无 warning**。
- Python 执行链语句与分支综合覆盖率 **95.40%**，高于要求的 90%；没有排除生产文件或错误分支。
  16 个跳过项涉及显式启用的真实服务、额外真实数据集、外部观测服务和实时性能验收，不能记为通过。
  2 个 deselected 遵循仓库默认的 `-m 'not slow'` 选择规则。

最终回归命令：

```bash
uv sync --locked --extra observation --extra production-traces
PERF_BENCHMARK_OFFICIAL_TRACE_SAMPLES=/Users/zcw/Downloads/perf-benchmark-official-trace-samples-2026-09-21 \
uv run --no-sync pytest \
  --cov --cov-config=tests/executor/coverage.ini -q --tb=short --show-capture=no
```

代码规模检查按当前职责分类报告核心 11,848 行，较基线增加 775 行，超过 11,000 行软限制。
没有放宽门槛、挪动公共职责规避计数，检查不会因软限制产生 warning 或阻断。

## 使用与不兼容边界

使用 [agentx-replay 示例](../../examples/agentx-replay.yaml)，先将 AgentX 源数据准备为 v2 causal 制品，
再填写数据文件、服务地址和模型名称。有限源逐条覆盖仍使用 `trace-causal`。
完整配置与事实解释见[生产 Trace 文档](../production-traces.md)和[运行契约](../plugin-runtime.md)。

Prepared artifact v1 和旧 SQLite schema 均直接拒绝；当前为 artifact v2、SQLite schema 22。
没有兼容别名、fallback 或 migration。需要新制品时重新执行离线准备，既有结果文件不会被自动改写。
旧 `cache_salt_enabled` 开关已删除并明确拒绝；使用 `executor.settings.cache_isolation: none | salt | first_turn_prefix`。

`cache_phase` 描述独立服务准备与正式 runtime 的缓存隔离命名空间，不能用于划分请求测量阶段；
同 runtime 内的 AgentX warmup/profiling 以 `measurements.request.phase` 为唯一归属事实。
`first_turn_prefix` 在每次完整请求的首条有效 user 内容或 completions prompt 前幂等注入 marker，
并非只修改树根第一次请求；只支持 Chat、Responses、Completions，Embedding/Rerank 拒绝。
marker 会改变实际输入文本，没有宣称补偿其 token 开销；可按后端能力显式改选 `salt`。
两种策略的区别与待做实证见[缓存隔离说明](agentx-prefix-cache-isolation-2026-10-27.md)。

## 仍未验收的范围

**这些变更不构成“所有官方发布全量验收”或“官方成绩等价”的证明。**

- 现有 20-root 256k 样本的独立解析审计保留全部 3,055 个模型请求，另有 65 个 subagent marker。
  该审计验证源路径、输入输出长度、hash 序列、唯一身份与合法 DAG，未对整个样本生成全部正文或执行真实模型请求。
- 官方目录列出的 full / 256k 完整发布各 393 roots，完整下载、全部发布历史的清单与逐条执行尚未完成。
  本轮 Hugging Face 元数据/下载访问未成功；当前证据不能外推到未验证发布。
- 未运行真实 GPU 模型、服务端缓存实证、正式长时 AgentX 对照或固定空闲压测机上的开销与尾延迟验收。
  既有 C1000 问题与门槛保持原结论，未为本次功能改动重跑无关校准。
- 本项目生成器可复现不等于与官方产生相同正文。官方角色重建、前缀 cache bust、idle cap、场景锁和错误分类等完整场景语义未获得统一端到端等价证明。
- 独立 AgentX 指标只提供已验证的公式及 phase 归属；场景锁、context overflow、协议输出资格和缓存隔离缺证时保留 unknown，`submission_valid` 不会据普通运行成功变成 true。

功能正确性修复及独立模式有合入价值；全量数据支持、官方结果等价和性能验收须分别依据上述缺失证据判断，
不能仅据单元测试、样本审计或 mock HTTP 成功宣称完成。

## Standards

PR #82 的独立审查以 `7077012b` 为起点，发现 1 项 P2 标准违反，已修复：

- 三协议首条文本定位器将 Serde 错误原样传播，类型错误可能带出输入字符串，进而进入 Run 错误、日志和失败 Hook。
  这违反 [AGENTS.md](../../AGENTS.md) 的“领域对象、Hook、日志和 SQLite 禁止保存正文”约束。
  现在七处 Serde 失败只返回固定结构错误。原始复现先失败后通过；Rust、PyO3 与公开 Executor 回归检查异常
  `str/repr` 不含正文，Coordinator→SQLite/log 端到端回归验证输入不会进入失败记录，且没有伪造 Attempt。

其余审查范围未发现可确认的标准违反或需要单独处理的 Fowler smell。规范审查复核后的待处理项为 0。

## Spec

同一原始 head 的需求审查及其嵌套边界复核发现 4 项 P2，已修复：
依据为[合入评估](agentx-integration-impact-2026-10-26.md)中核对每条有效源请求、context chain、SPAWN/JOIN
和时间关系的要求，以及[生产 Trace 契约](../production-traces.md)中“异步启动不会凭空变成同步等待”和启动锚点规则。

- `async_launched` 子代理被误加同步 JOIN；现在异步子树不向父作用域提供 JOIN 或等待终端。
- 分支存在自身请求时漏掉尚未 JOIN 的同步后代终端；现在自身链尾与待等待的同步后代一起向上传递。
- 异步孙任务的完成时间污染同步父作用域结束时间；现在推断值包含自身请求、同步子任务有效结束和直接启动时刻，
  排除异步完成时间，并保留同步后代显式 `duration_ms` 的边界。
- 无模型请求的中间 wrapper 丢失祖先启动依赖；现在未锚定的入口逐层向上传递，由最近可用的祖先建立启动依赖。

六个源解析回归先复现失败，修复后与本地官方样本相关检查共 59 项通过。独立复核确认以上边界均被覆盖，
没有发现本次修复引入的新需求问题；需求审查复核后的待处理项为 0。真实后端验证按用户要求保留，不列为本轮阻塞项。

审查汇总：Standards 1 项、Spec 4 项，均已修复；两条审查轴均无剩余问题。
