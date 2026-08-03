# 配置校验规则

配置使用 Pydantic 严格模型。未知字段、错误类型、非法 `kind` 和已知的跨字段冲突都在
prepare/run 之前失败。

```bash
uv run perf-benchmark validate --config case.toml
```

## 顶层和废弃路径

顶层只允许 `metadata`、`target`、`dataset`、`selection`、`workload`、`trials`、
`warmup`、`quality`、`results`。`target`、`dataset`、`workload`、`results` 必填。

旧 `sampling`、`sweep`、`output` 会分别提示改用 `selection`、`trials`、`results`；不存在
隐式别名或双解析器。

## Target 与 Dataset

- `dataset.adapter` 必须显式配置；`path` 与 `huggingface` 必须且只能选一个。
- HuggingFace 只能绑定/ 推导 `reader.kind="huggingface"`。
- Adapter 产生的 input kind 必须是 Protocol 接受集合的子集；streaming capability 也必须兼容。
- Adapter 和 Builder 必须支持 workload 需要的 independent/conversation unit kind。
- `tokenizer`、`shared_prefix`、conversation context 等仅能与声明相应 capability 的 Plugin 组合。
- `idle_gap_seconds` 需要 `allow_user_key_fallback=true`，两者只能用于 Session workload。
- 本地 tokenizer 无法确认或指纹不一致时按配置报错/告警，不猜测相似模型。

Dataset 内存配置必须满足：

```text
ingest_batch_bytes + prefetch_mb * 1 MiB
+ max(4 MiB, memory_budget_mb * 1 MiB / 4)
<= memory_budget_mb * 1 MiB
```

## Selection 与 Allocation

- `measured_count` 是正整数或 `"all"`；`measured_count_multiplier` 是正整数，两者互斥。
- Multiplier 只支持 fixed-concurrency Sweep；Adaptive 必须使用 multiplier。
- 多 Trial 下 `measured_count="all"` 不能与 `measured_allocation="disjoint"` 组合。
- `input-token-range` 至少配置 minimum/maximum 之一，且 minimum 不得大于 maximum。
- `first` / `historical-earliest` 的 `limit`、分组 quota 数量都必须为正整数。
- 已知 `first.limit < measured_count` 时在 Pydantic 阶段报出精确 selector index 和数值。
- Orderer 不得改变候选数量；Composite 至少有一个 key。

数据准备后会再校验最终候选数。错误包含 Trial/长度条件、每个 Selector 的前后
数量、数据集总数、warmup 需求、measured 需求和缺口。Selector 中间数量小于显式需求
会告警，但会继续执行链以保留完整诊断。
该校验优先于 target model、server diagnostics 和 MySQL preflight；供给不足时不会创建
running Run/Trial 事实，也不会向这些服务发送请求。

## Workload、Trials 和 Warmup

- `fixed-concurrency.on_exhaustion="cycle"` 必须配置有限 `duration_s`。
- Rate、并发、在途数、active sessions 和 timeout 必须为正数；retry 数为非负整数。
- Sweep 只支持 fixed-concurrency；`concurrencies` 非空、不重复。
- Adaptive 并发必须严格递增，需要 capacity 条件，禁止 `length_pairs`。
- `length_pairs` 中的输入/输出 token 为正整数，pair 不能重复。
- `first-turn` warmup 只支持 Session workload；`request-count/request-ratio` 只支持独立请求。
- Warmup count/concurrency 必须为正整数，ratio 范围为 `(0, 1]`。

Session 的 think-time、admission、context 和 error policy 都使用各自的严格判别模型。
`skip_first_turn` 只改变正式 Session 的 turn 范围，不是 warmup。

## Results 和 Quality

- `results.database` 必填；queue/batch/flush 上限必须为正数。
- 同一 Result Sink kind 不能重复绑定；MySQL host/user/database 不能为空。
- Exporter 必须有 output 路径；`export` CLI 不接受 Run TOML。
- Quality operator 为 `<=`、`>=`、`<`、`>`，threshold 非负，同一条件组不能重复 metric。

`validate` 不会发 HTTP。数据记录字段、数据真实数量和磁盘上限在 prepare 验证；目标
模型、endpoint 和远程 sink 连通性在 exact allocation 之后的 Run preflight 使用实际外部状态验证。
