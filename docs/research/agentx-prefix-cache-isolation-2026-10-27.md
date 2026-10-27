# AgentX 重复测试的 prefix-cache 隔离

核实日期：2026-10-27。官方实现以 AgentX harness v1.0.7（`0f885254c30522e58b601848ca70d5bed1662694`）为准。当前 `master` 固定在 `e4bb2f835ffedbbe6b76252ea5c93caec68c5faf`；两者之间的变更未修改下文的 `cache_bust.py` 和 `worker.py`。[版本差异](https://github.com/SemiAnalysisAI/agentx-harness/compare/0f885254c30522e58b601848ca70d5bed1662694...e4bb2f835ffedbbe6b76252ea5c93caec68c5faf)

## 官方方案：每次根轨迹回放隔离，轨迹内部保留复用

官方 AgentX 场景要求 `first_turn_prefix`。默认参数会自动补齐；用户显式指定其他位置会被场景校验拒绝。[场景要求](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/common/scenario/inferencex_agentx_mvp.py#L32-L43)、[配置校验](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/common/scenario/validator.py#L503-L544)

| 问题 | 官方源码事实 |
| --- | --- |
| 如何生成 | `SHA256(benchmark_id:recycle_pass:trajectory_index:trace_id)` 取前 12 个十六进制字符，形成 `[rid:xxxxxxxxxxxx]` 加两个换行。`trace_id` 使用去掉子分支后缀的根轨迹 ID。[生成与根 ID](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/cache_bust.py#L29-L112) |
| 跨独立测试 | 普通 CLI 为每个 benchmark run 默认生成 UUID4 派生的 `benchmark_id`，与 `random_seed` 分开；本地多次运行的每个 variation/trial 也生成新 UUID4。因此固定数据和随机种子不会默认复用上一轮 marker。[单次运行](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/cli_runner/__init__.py#L77-L114)、[本地多次运行](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/orchestrator/local_executor.py#L39-L40) |
| Run、lane、root 的粒度 | marker 属于一次根轨迹树的回放，由 `root_correlation_id` 索引；lane 编号参与生成，但不是永久绑定一个 marker。相同轨迹重新回放时递增 `recycle_pass`，使用新的根身份和 marker。[按树保存](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/cache_bust.py#L39-L76)、[lane 重播](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L1606-L1643) |
| warmup → profiling | 同一轨迹树沿用完全相同的 marker；账本跨阶段保留，phase 不参与摘要。这样预热的 KV cache 可以用于正式阶段。[跨阶段账本](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L208-L223)、[摘要不含 phase](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/cache_bust.py#L91-L108) |
| 子分支与每次请求 | 所有后代解析同一个根 marker，不为每个请求重新随机。FORK 子分支继承父级已加 marker 的共享前缀，避免再次注入；SPAWN 子分支使用同一根 marker 正常注入。[树级复用](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L1888-L1933)、[分支注入](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/workers/worker.py#L373-L412) |
| 插到哪里 | 插在实际发送前缀的第一个 user message 内容前；每次构建请求幂等处理，不叠加相同 marker。发生 `reset_context` 时选择最后一次 reset 后仍会发送的前缀，而不是已丢弃的原始第 0 轮。[插入内容](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/workers/worker.py#L213-L244)、[有效前缀](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/workers/worker.py#L344-L412)、[reset 定位](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/workers/worker.py#L451-L466) |

这是修改请求文本来隔离回放。对固定版本执行源码的检索未发现运行、重播或阶段切换时调用服务端 prefix/KV cache flush API；源码明确保留预热向正式阶段传递缓存的行为。[预热缓存继承](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/workers/worker.py#L1341-L1366)

**隔离边界推论：** marker 前若存在相同的 system 消息或 chat template 前缀，这部分仍可能共享 prefix cache；文本扰动从 marker 的分歧处起生效。因而 first-user marker 与“从首个缓存块开始隔离”不是严格同义。marker 会修改输入文本；官方 composer 的 token 预算补偿只适用于 synthetic，WEKA 等非 synthetic 的这些预算为零，不能把 AgentX trace replay 描述为已对每个实际 marker 精确抵消 token 开销。[非 synthetic 预算](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/dataset/composer/base.py#L120-L146)、[marker 长度估计](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/cache_bust.py#L115-L139)

## 本项目的可配置隔离策略

统一配置为 `executor.settings.cache_isolation: none | salt | first_turn_prefix`，默认 `none`。[AgentX 示例](../../examples/agentx-replay.yaml) 显式选择 `first_turn_prefix`，也可切换为 `salt`。

| 模式 | 请求行为 | 适用协议与边界 |
| --- | --- | --- |
| `none` | 不发送 salt，不注入 marker | 默认模式，不主动隔离重放缓存 |
| `salt` | 发送顶层 `cache_salt`，不改写模型输入文本 | 五种 Executor；依赖目标后端实际采用该字段 |
| `first_turn_prefix` | 每次构建完整请求，在首条有效 user 内容或 completions prompt 前幂等插入 `[rid:…]` marker | Chat、Responses、Completions；Embedding/Rerank 拒绝此模式。后续 snapshot、recorded/live 请求仍携带同一前缀且不叠加 marker |

`agentx-replay` 使用 `replay_graph_id` 作为树级作用域：根和全部子分支共享同一盐或 marker，t* warmup→profiling 保持不变；新树重放和新 Trial 使用新值。普通回放按 Trial/cycle 分域，独立的 `application.preparation` 与正式阶段使用不同作用域。marker 不是只在树根第一次请求中出现，也不会逐请求随机化。[请求准备实现](../../perf_benchmark/runtime/http/request.py)

在 vLLM 支持并实际采用 `cache_salt` 的执行路径上，salt 进入首个缓存块的哈希；不同 salt 无法复用同一前缀缓存，后续块通过前序哈希继承隔离。因此它能够解决重复测试污染，并保持同一轨迹树内部的合理命中，同时不往 prompt 增加 marker 文本；隔离范围可以覆盖官方 first-user marker 之前的公共 system 前缀。[vLLM 官方说明](https://docs.vllm.ai/en/latest/design/prefix_caching/)

两种策略都保留为显式选择：marker 通过实际输入文本形成分歧，salt 依赖目标后端及相关缓存存储路径采用该字段。marker 会修改实际输入文本，不能承诺原始输入 token 数不变或已经精确补偿；服务端 usage 仍是实测来源。原始数据集正文不被改写。两种模式均已通过客户端 HTTP→SQLite 端到端验证，覆盖树内共享、新树换域和 warmup→profiling 延续；这些发送侧事实不能替代真实后端隔离验收。[E2E](../../tests/e2e/test_agentx_replay.py)

## 后端验收

在缓存容量足够、期间没有驱逐的条件下，分别对 salt 与 marker 按作用域 `A → A → B → B` 请求，核对后端 cached tokens 或缓存命中计数是否呈现预期的首次填充、同域复用与跨域隔离。salt 模式另核对模型输入文本未变；marker 模式核对实际新增输入 tokens，并单独识别 marker 之前仍可共享的公共前缀。TTFT 只能作为辅助证据，不能单独证明命中或隔离。当前未执行这两种模式的真实后端验收，不能把客户端测试通过写成缓存效果已验证。
