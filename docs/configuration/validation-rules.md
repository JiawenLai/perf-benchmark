# 配置校验规则

配置使用严格模型：未知字段、错误类型、非法枚举和不满足条件的字段组合都会失败。推荐每次运行前执行：

```bash
uv run perf-benchmark validate --config case.toml
```

本页集中列出不容易从单字段类型看出的组合规则。

## 通用规则

- 顶层只允许 `metadata`、`target`、`dataset`、`sampling`、`workload`、`sweep`、`warmup`、`quality`、`output`；
- `target`、`dataset`、`workload`、`output` 必填；
- 所有配置子模型都禁止未知字段，拼写错误不会被忽略；
- 正整数必须大于 0，非负数允许 0；
- `metadata` 只允许 `cpu`、`gpu`、`gpu_count`、`replica_count`、`engine`、`engine_params`、`software_info`、`hardware_info`；
- 旧版 `arch`、`gpu_num`、`replicas`、`backend`、`other_params` 已改名，`case_id` 已删除；Run ID 由系统自动生成。

## Target 与 Dataset capability 兼容

Dataset 与 protocol 不按名称交叉表校验。Adapter 声明产生的 `ModelInput` kind，
protocol 声明接受的 kind。Protocol 必须覆盖 adapter 的全部可能输出；
ComponentGraph 在 Run 前执行子集校验。

- chat：`openai-messages`、公开 chat adapter、会话 adapter；
- completion：`openai-completions`；
- embedding：`openai-embeddings`；
- rerank：`openai-rerank`；
- audio：`openai-audio`。

Protocol 同时声明 streaming capability；例如 embedding/rerank 不支持流式时，
`target.stream = true` 会在组装阶段失败。

另外：

- endpoint 不会随 protocol 自动改写，错误路径可能通过配置校验但在服务预检/请求时失败；
- `model = ""` 允许通过配置校验，运行前会通过 `/v1/models` 解析模型。

## Dataset 组合规则

### Adapter capability 与 builder

- canonical 配置只使用 `format + adapter`，不配置 `recipe` 或 `builder`；
- 旧 `mapped-chat/conversation-recipe + recipe` 在配置边界转为直接 adapter 名；
- 请求 workload 自动选择 independent builder，会话 workload 自动选择 conversation builder；
- adapter 必须声明支持相应 unit kind；
- `shared_prefix`、`tokenizer` 和必需 context 都通过 adapter capability 校验；
- `tokenizer.kind = "local"` 必须提供存在的本地目录，配置指纹时必须与目录内容一致；
- `tokenizer.kind = "auto"` 的 `on_unmatched` 只能为 `error` 或 `warn`，并在模型预检后解析；
- `mt-bench` 要求会话 workload 使用 `append-actual-output` context。

### Conversation fallback

- `allow_user_key_fallback` 和 `idle_gap_seconds` 只能用于会话 workload；
- 配置 `idle_gap_seconds` 时必须同时启用 fallback；省略时同一 user key 不按空闲间隔拆分。

### 内存边界

必须满足：

```text
ingest_batch_bytes + prefetch_mb × 1 MiB
+ max(4 MiB, memory_budget_mb × 1 MiB / 4)
<= memory_budget_mb × 1 MiB
```

`max_work_db_bytes`、batch/prefetch 上限、cache TTL 等只要配置就必须为正数。
外部 MB 配置统一使用 `1 MB = 1024 × 1024 bytes`，运行时换算为精确整数 bytes 执行硬上限。

## Sampling 规则

- `input_tokens_min <= input_tokens_max`；
- `output_tokens_min <= output_tokens_max`；
- `selector = "first"` 必须提供正整数 `count`；
- `selector = "historical-earliest"` 必须提供正整数 `count`，且有历史开始时间的 unit
  数量不得少于 `count`；
- `selector = "random-without-replacement"` 必须提供正整数 `count` 和 `seed`；
- `orderer = "random"` 必须提供 `seed`；
- `selector = "per-group-quota"` 必须提供正整数 `per_group_count`、`group_field` 和 `seed`；
- `group_field` 只能为 `user_key` 或 `group_key`；
- `count` 超过长度过滤后的可用 unit 数会在建立 selection 时失败。

最后一条属于运行前数据校验，因为只有读取 dataset 后才知道可用数量。

## Workload 与 unit kind

| workload | 自动选择的 unit/builder |
|---|---|
| `fixed-concurrency`、`request-rate`、`historical-replay` | independent / `independent-request` |
| `fixed-active-sessions`、`session-request-rate` | conversation / `conversation-trace` |

其他规则：

- `fixed-concurrency.on_exhaustion = "cycle"` 必须配置有限 `duration_s`；
- `request-rate` 和 session rate 的所有 rate、burstiness、在途上限都必须为正数；
- `historical-replay` 的 `time_scale` 和在途上限必须为正数；
- `historical-replay` 运行时要求每条 unit 有历史创建时间，并按时间升序；
- 所有 workload 的 `drain_timeout_s` 必须为正数。

## 会话规则

### Context 和首轮 warmup

- `warmup_first_turn = true` 必须使用 `context.kind = "append-actual-output"`；
- `append-actual-output.max_mb` 必须为正数，且必须能精确换算为整数 bytes；
- `skip_first_turn` 是布尔值，`max_request_turns` 如配置必须为正整数；
- `max_turn_retries` 必须为非负整数。

### Think time

- `fixed.seconds >= 0`；
- distribution 的 `mean_seconds > 0`、`minimum_seconds >= 0`；
- `uniform` 和 `lognormal` 必须配置 `stddev_seconds`；
- `exponential` 禁止配置 `stddev_seconds`；
- uniform 必须满足 `mean_seconds >= sqrt(3) × stddev_seconds`，避免产生负区间；
- `maximum_seconds` 如配置，必须大于等于 `minimum_seconds`；
- recorded think time 所需历史时间字段是否存在，会在实际计算 turn 间隔时验证。

### Session admission

- `weighted-ready-vs-new` 的两个 weight 都必须为正数；
- `fixed-session-arrival-rate.session_rate`、`burstiness` 必须为正数；
- `historical-session-arrival.time_scale` 必须为正数；
- 历史会话准入在运行时要求会话有历史开始时间且按升序排列。

## Sweep 规则

- sweep 只支持 `fixed-concurrency`；
- `concurrencies` 不能为空、必须为互不重复的正整数；
- `units_per_trial` 必须为正整数，或与 `concurrencies` 等长的正整数数组；
- `length_pairs` 中每一项是 `[正输入 token, 正输出 token]`，并且不能重复；
- `threshold_tolerance_pct` 范围为 0～100；
- `concurrency_tolerance` 必须为正整数。

auto tune 还要求：

- 至少两个严格递增的 seed concurrency；
- 必须配置至少一条 `quality.capacity`；
- 不能同时配置 `length_pairs`。

dataset 建立 selection 后还会验证数据量：

- `reuse` 至少需要各 trial 数量的最大值；
- 普通 `disjoint` 至少需要各 trial 数量之和；
- auto tune `disjoint` 按“已测试 seed 前缀 + 搜索最坏路径”计算最低 selection 容量，实际 Trial 按执行顺序领取不重复区间；
- 每个 length pair 都独立满足上述数量要求。

若 selector 为 `first`、`historical-earliest` 或 `random-without-replacement`，显式
`sampling.count` 低于上述需求时会在读取数据集前失败。其他 selector 或经过过滤后的
真实 selection 数量不足时，会在任何 Trial 发请求前失败，并提示最低需求、实际数量和可调整字段。

## Warmup 规则

- warmup 当前只支持请求型 workload；
- `requests` 与 `ratio` 必须恰好配置一个；
- `requests` 必须为正整数；
- `ratio` 范围为 `(0, 1]`；
- `concurrency` 必须为正整数；
- `data_source` 当前只能是 `trial-prefix`。

## Quality 规则

- criterion 的 `operator` 只能是 `<=`、`>=`、`<`、`>`；
- `threshold` 必须为非负数；
- `goodput` 只允许 `ttft_ms`、`e2e_ms`、`tpot_ms`、`decode_throughput`；
- `sweep_guard` 和 `capacity` 只允许文档列出的 trial 聚合指标；
- 同一组 criteria 中不能重复 metric；
- `sweep_guard_logic`、`capacity_logic` 只能为 `all` 或 `any`。

## Output 规则

- `result_db` 必填；
- `save_local = false` 时必须启用远端；
- `push_remote = true` 时必须存在 `[output.remote]`；
- 配置 `[output.remote]` 且 `push_remote` 未设为 false 时，远端自动启用；
- `result_queue_size`、`result_batch_size`、`result_flush_interval_s` 和远端端口/超时必须为正数；
- remote 的 host、user、database 不能为空。

## 配置通过后仍可能失败的检查

Pydantic 配置校验无法提前知道外部数据和服务状态，以下检查发生在 validate 后的数据准备或 Run 启动阶段：

- dataset path 是否存在、文件结构是否符合 `format`；
- 原始字段是否符合 adapter；
- sampling/sweep 需要的数据量是否足够；
- 历史回放时间字段是否完整且有序；
- work_dir 磁盘空间和数据库大小边界；
- `/v1/models` 能否解析模型；
- 目标 endpoint 是否可访问；
- 远端 MySQL 是否可连接。

因此 `validate` 成功表示配置结构和静态组合有效，不等于外部依赖一定可运行。首次使用新 dataset 时，建议继续执行 stats 或小规模冒烟测试。
