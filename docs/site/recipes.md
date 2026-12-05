# 完整配置与启动命令

查看和下载实际内置的网页场景，或用仓库样例运行命令行测试。

## 网页使用与占位符

在「设置 → 场景管理」上传自定义 YAML。在[启动测试](/#/control)选择内置或自定义场景，填写参数后启动。工作台为每个任务分配独立的 SQLite 与日志。

占位符必须占满一个 YAML 字段。可使用 `STR`、`INT`、`FLOAT`、`BOOL`，以及 `STR[]`、`INT[]`、`FLOAT[]` 列表。类型尾部加 `?` 表示选填，例如 `<| INT?=2 |>` 会预填 2，清空也使用 2。字段行尾注释会显示在启动表单。

## 内置模板下载

下载后可修改固定值，再通过工作台上传。模板内的占位字段在启动页填写。

### 已有数据集

先选方法，再从已登记的数据集中选一份。默认保留原题和输出预算。选择「统一设置」可为每条请求设置输出长度。

| 测试方法 | 适用场景 |
| --- | --- |
| [固定并发](../../examples/workbench/01-fixed-concurrency.yaml "预览 YAML") | 保持指定并发，跑完数据或按会话数、时长结束。可选连接复用、取消、失败重试，多轮数据可启用首轮预热。 |
| [并发扫描](../../examples/workbench/02-concurrency-sweep.yaml "预览 YAML") | 顺序比较多个并发档位，支持按档设置会话数及 Pareto 比较。 |
| [请求速率测试](../../examples/workbench/03-request-rate.yaml "预览 YAML") | 按固定请求速率或多个速率档位发压。多轮可分别控制每秒到达的会话和请求。 |
| [SLO 容量搜索](../../examples/workbench/04-slo-search.yaml "预览 YAML") | 给出并发上限和延迟目标，自动寻找满足条件的并发。 |

### 生成数据

| 配方 | 输入 |
| --- | --- |
| [随机单轮](../../examples/workbench/05-random-single.yaml "预览 YAML") | 精确指定每条请求的输入与输出，例如 4K 输入、1K 输出。 |
| [随机多轮对话](../../examples/workbench/06-random-multiturn.yaml "预览 YAML") | 指定会话数、轮数、首轮完整输入、后续每轮的输入增量和输出预算。可填写系统和用户提示。 |
| [共享前缀预热](../../examples/workbench/07-shared-prefix-warmup.yaml "预览 YAML") | 指定输入、共享前缀长度和组数，先预热缓存，再运行正式请求。 |

## 单轮命令行样例

从仓库根目录打开两个终端，先启动模拟服务，再执行 Run。

```bash
uv run python examples/scenarios/mock_server.py
```

```bash
uv run perf-benchmark run examples/openqa-sample.yaml
```

[openqa-sample.yaml](../../examples/openqa-sample.yaml "预览 YAML")

## 速率与负载阶段

固定到达率场景可在内置模板中选择。Ramp/Hold 样例演示按时间爬坡并单独测量保持阶段，接入前填写真实服务和数据。

[ramp-hold.yaml](../../examples/ramp-hold.yaml "预览 YAML")

## 多轮命令行样例

复用同一个模拟服务运行 ShareGPT 样本。回放生产轨迹前需准备对应 Parquet，并填写目标地址及模型。

```bash
uv run perf-benchmark run examples/sharegpt-sample.yaml
```

[sharegpt-sample.yaml](../../examples/sharegpt-sample.yaml "预览 YAML")

[agentx-replay.yaml](../../examples/agentx-replay.yaml "预览 YAML")
