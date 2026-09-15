# 原始 Trace 回放

timeline 路径为 Loader → production-trace Normalization → trace-timeline Selector →
PreparedCorpus / 临时 BlobStore → trace-timeline Scheduler → openai-completions → SQLite。
每次来源请求独立成为一个 Session。AgentX causal 使用同一准备路径和独立的 trace-causal
Selector/Scheduler 执行来源依据的依赖图，详见下文。两种模式均使用固定输入快照。

`examples/trace-timeline.yaml` 使用人工编写的三条格式 fixture，不是生产数据样本。
填写目标模型、tokenizer 路径、端点与上下文上限后运行：

```bash
uv run perf-benchmark run examples/trace-timeline.yaml
```

准备和发送都不添加 Chat template；直接使用目标 tokenizer 的合法普通 token IDs。
输入长度加目标输出长度超过配置上限时失败，绝不静默截断。Selector 的 `limit` 明确选择
时间最早的 N 次请求；原始文件仍由既有 Loader 读取，没有强制离线转换步骤。

## 来源格式

| source | 输入 | 来源时间与边界 |
| --- | --- | --- |
| qwen-bailian | 原始 JSONL，包含 chat_id、parent_chat_id、turn、timestamp、input_length、output_length、hash_ids | 秒；16 token block。To-C/To-B/Coder/Thinking 使用相同字段映射，保留原始 type 与父标识 |
| mooncake | Conversation/ToolAgent/Synthetic JSONL，timestamp、input_length、output_length、hash_ids | 毫秒；512 token block。不从前缀补造来源会话 |
| burstgpt | CSV，Timestamp、Request tokens、Response tokens、Log Type、Session ID、Elapsed time | 秒；只给 Conversation log 记录来源 Session。使用官方 without_fails 子集；输出长度零直接拒绝 |
| azure-2024 | CSV，TIMESTAMP、ContextTokens、GeneratedTokens | 官方 UTC 时间。无时区后缀按该来源已声明的 UTC 解释，不补造会话/缓存 |
| servegen | 官方 save_requests_to_csv 的语言/reasoning 输出：request_id、timestamp、input_tokens、output_tokens，以及可选 reason_ratio | 秒；标记 statistically_synthetic。生成器独立运行。拒绝多模态字段或将匿名数组当 token IDs |
| agentx | WEKA 对象：id、block_size、hash_id_scope=local、requests；n/s 请求和嵌套 subagent | 会话内秒；必须配置 root_interval_s，为各根记录创建显式合成到达计划。保留分支标签、来源模型和已提供的 timing 信息 |

相对时间在 Arrow 中借助 UTC epoch 锚点表示，精度为微秒；metadata 的 `source_time_basis`
明确区分 trace_relative、utc 和 synthetic_root_arrivals。这些值不能当成真实生产 UTC 时间。

相同来源作用域及完整前缀路径生成相同 token IDs。不同祖先后的相同块标识不强制共享；
AgentX 不同根会话之间隔离 hash 作用域。未知后缀独立合成，未知块信息不会变成缓存命中。
这里的散列只用于为 token 合成派生确定性 RNG seed，不扫描来源文件、不保存来源内容指纹。
已有 tokenizer fingerprint 保留。

## 调度、取消与结果

Selector 按 created_at/source_order 排序，Scheduler 将首条来源时间映射到本次调度起点。
`time_scale=2` 将时间线压缩一半；正文长度不变。同一来源分支的请求允许重叠。
落后时保留原 target，不跳过请求、不重设时钟。队列溢出使 Run 失败，已提交结果保留。
取消会中断远期到达等待，不用等待下一条来源请求的时间点。

配置一个 Run 的多个 Trial 时复用本次准备结果；收尾释放 BlobStore。无 Parquet 准备包或
独立 manifest，性能结果只写 SQLite schema 14。请求正文不进入 SQLite；来源标签和合成说明
进入已存在的 metadata，usage 为服务端观测值，缺失仍未知。

AgentX 另外支持 causal：normalization.mode=causal，selector/scheduler 均选择 trace-causal；
参见 `examples/trace-causal.yaml`。根到达间隔由 root_interval_s 显式提供并标为合成。WEKA 请求顺序、
subagent 与后台状态用于重建 fork/join/启动或完成关系，标为 reconstructed_weka，不宣称真实工具因果。
未知间隔保留原时间“不早于”约束，不能填零；同分支严格串行，timeline 则每请求独立 Session 并允许重叠。

causal Selector 的 max_graphs 只选择完整根图。缺失引用、身份冲突、分支乱序、环以及隐式串行约束
造成的死锁在执行前拒绝。Scheduler 必须配置 max_active_sessions 和 max_concurrency，可选
max_pending_requests、time_scale。根图原子预留所有分支，完成后释放；SQLite 独立保存图覆盖与
reserved_sessions，不把等待首节点的 Session 当成实际活跃。默认不重试；前驱请求失败仍释放完成边，
未实际启动则不能释放启动边。取消不会生成未开始请求的失败记录。

真实 vLLM/SGLang 和完整客户端性能矩阵仍须在有前置条件的环境验收。

来源约定：[Bailian](https://github.com/alibaba-edu/qwen-bailian-usagetraces-anon)、
[Mooncake](https://github.com/kvcache-ai/Mooncake/tree/main/FAST25-release)、
[BurstGPT](https://github.com/HPMLL/BurstGPT)、
[Azure 2024](https://github.com/Azure/AzurePublicDataset/blob/master/AzureLLMInferenceDataset2024.md)、
[ServeGen](https://github.com/alibaba/ServeGen)、
[AgentX methodology](https://inferencex.semianalysis.com/agentx/methodology)。
