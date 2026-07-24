# 配置总览

配置文件使用 TOML。最容易理解的方式是把它分成四层：

1. `target`：请求发到哪里、按哪种协议发送；
2. `dataset` + `sampling`：原始数据如何读取、转换、筛选和排序；
3. `workload` + 可选的 `sweep`/`warmup`：按什么节奏、并发或会话模型发请求；
4. `quality` + `output`：怎样判断请求/试验是否达标，以及结果保存到哪里。

## 顶层配置块

| 配置块 | 必填 | 作用 | 详情 |
|---|---|---|---|
| `[metadata]` | 否 | 记录架构、GPU、副本、推理后端及软硬件快照 | [Metadata](metadata.md) |
| `[target]` | 是 | 目标服务地址、协议、模型、鉴权和请求扩展 | [Target](target.md) |
| `[dataset]` | 是 | 数据源格式、字段适配、构建方式、缓存和内存边界 | [Dataset](dataset.md) |
| `[sampling]` | 否 | 对构建后的 workload unit 做长度过滤、抽样和排序 | [Sampling](sampling.md) |
| `[workload]` | 是 | 选择 5 种负载模型之一，并配置其调度参数 | [Workload](workload.md) |
| `[sweep]` | 否 | 对 fixed-concurrency 执行多并发试验或自动容量搜索 | [Sweep](sweep-warmup-quality.md#sweep) |
| `[warmup]` | 否 | 正式试验前使用 trial 前缀数据预热 | [Warmup](sweep-warmup-quality.md#warmup) |
| `[quality]` | 否 | 定义 goodput、扫压保护线和容量判定条件 | [Quality](sweep-warmup-quality.md#quality) |
| `[output]` | 是 | 控制 SQLite、控制台和远端 MySQL 结果保存 | [Output](output.md) |

没有显式配置的可选块中，`sampling` 和 `quality` 会使用默认值；`sweep` 和 `warmup` 默认关闭。

## 最小可运行示例

```toml
[metadata]
cpu = "Intel Xeon Platinum 8468V"
gpu = "NVIDIA H20"
gpu_count = 8
replica_count = 1
engine = "vllm"

[target]
base_url = "http://127.0.0.1:8000"
protocol = "openai-chat"
endpoint = "/v1/chat/completions"
model = "your-model"

[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
work_dir = "work"

[workload]
kind = "fixed-concurrency"
concurrency = 4

[output]
result_db = "results/run.db"
```

等价的默认行为包括：全部选取、保持原始顺序、流式请求、本地保存结果、不执行 sweep 和 warmup。

## `metadata`

重构后的 metadata 字段为：`cpu`、`gpu`、`gpu_count`、`replica_count`、`engine`、`engine_params`、`software_info`、`hardware_info`。相较旧版本，`arch` 改为 `cpu`、`gpu_num` 改为 `gpu_count`、`replicas` 改为 `replica_count`、`backend` 改为 `engine`、`other_params` 改为 `engine_params`，并删除了 `case_id`。它是严格模型，不能写任意字段。完整说明见 [Metadata 配置](metadata.md)。

Run ID 由程序自动生成，不属于 metadata。

## 先按场景选配置组合

| 想测试什么 | 数据 unit | `workload.kind` | 常见补充配置 |
|---|---|---|---|
| 固定并发下的吞吐和延迟 | `independent` | `fixed-concurrency` | 可配 `sweep` |
| 指定 RPS 下的服务表现 | `independent` | `request-rate` | 配 `arrival` 和并发上限 |
| 按历史请求时间回放 | `independent` | `historical-replay` | chat 用 `openai-messages`，completion 用 `openai-completions` |
| 始终维持 N 个活跃多轮会话 | `conversation` | `fixed-active-sessions` | 配 `think_time`、`context` |
| 同时控制请求率和会话准入 | `conversation` | `session-request-rate` | 再配 `session_admission` |

请求型 workload 自动构建 independent unit，会话型 workload 自动构建 conversation
unit。Adapter capability 不支持所需 unit 时会在运行前失败。

## 配置如何生效

```text
读取 TOML
  → 应用 --set 覆盖
  → 严格校验字段、类型和跨配置关系
  → 读取并标准化 dataset
  → 构建 independent request 或 conversation unit
  → 执行 sampling
  → 规划 trial / warmup / sweep
  → 发送请求并保存结果
```

所有配置模型都禁止未知字段。字段名拼错不会被忽略，而会直接校验失败。

## 校验和查看最终配置

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=16
uv run perf-benchmark schema --output docs/reference/config-schema.json
```

也可以不使用配置文件，直接按配置路径传参：

```bash
uv run perf-benchmark validate \
  --base-url http://127.0.0.1:8000 \
  --dataset-path data.jsonl \
  --work-dir work \
  --workload-kind fixed-concurrency \
  --concurrency 4 \
  --result-db results/run.db
```

完整规则见 [CLI run](../cli/run.md#cli-参数如何对应-toml)。

完整的跨字段限制见 [配置校验规则](validation-rules.md)。JSON Schema 是机器可读的准确来源，本目录则解释每个字段会造成什么运行效果。
