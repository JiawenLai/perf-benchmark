# 完整配置与启动命令

查看和下载实际内置的网页场景，或用仓库样例运行命令行测试。

## 网页使用与占位符

在「设置 → 场景管理」上传自定义 YAML。在[启动测试](/#/control)选择内置或自定义场景，填写参数后启动。工作台为每个任务分配独立的 SQLite 与日志。

占位符必须占满一个 YAML 字段。`<| STR |>`、`<| INT |>`、`<| FLOAT |>`、`<| BOOL |>` 和 `<| INT[] |>` 分别生成对应类型的输入，尾部加 `?` 表示可选。字段行尾注释就是表单提示。

## 内置模板下载

下载后可修改固定值，再通过工作台上传。模板内的占位字段在启动页填写。

### 单轮 OpenQA · 并发扫描

[01-sweep-single-openqa.yaml](../../examples/workbench/01-sweep-single-openqa.yaml "预览 YAML")

### 单轮 LongBench · 并发扫描

[02-sweep-single-longbench.yaml](../../examples/workbench/02-sweep-single-longbench.yaml "预览 YAML")

### 多轮 ShareGPT · 并发扫描

[03-sweep-multiturn-sharegpt.yaml](../../examples/workbench/03-sweep-multiturn-sharegpt.yaml "预览 YAML")

### 单轮 OpenQA · 固定请求速率

[04-open-loop-single-openqa.yaml](../../examples/workbench/04-open-loop-single-openqa.yaml "预览 YAML")

### 多轮 ShareGPT · 固定会话与请求速率

[05-open-loop-multiturn-sharegpt.yaml](../../examples/workbench/05-open-loop-multiturn-sharegpt.yaml "预览 YAML")

### 多轮 SWE · 固定并发（20 分钟）

[06-fixed-multiturn-swe-20min.yaml](../../examples/workbench/06-fixed-multiturn-swe-20min.yaml "预览 YAML")

### 单轮 OpenQA · 短连接稳定性（7 天，含请求取消）

[07-soak-7day-short.yaml](../../examples/workbench/07-soak-7day-short.yaml "预览 YAML")

### 单轮 OpenQA · 长连接稳定性（7 天，含请求取消）

[08-soak-7day-long.yaml](../../examples/workbench/08-soak-7day-long.yaml "预览 YAML")

### 单轮 OpenQA · 自适应 SLO 搜索

[09-slo-search-single-openqa.yaml](../../examples/workbench/09-slo-search-single-openqa.yaml "预览 YAML")

### 单轮 LongBench · 自适应 SLO 搜索

[10-slo-search-single-longbench.yaml](../../examples/workbench/10-slo-search-single-longbench.yaml "预览 YAML")

### 多轮 ShareGPT · 自适应 SLO 搜索

[11-slo-search-multiturn-sharegpt.yaml](../../examples/workbench/11-slo-search-multiturn-sharegpt.yaml "预览 YAML")

### 单轮 OpenQA · Pareto 对比

[12-sweep-values-pareto.yaml](../../examples/workbench/12-sweep-values-pareto.yaml "预览 YAML")

### 单轮合成 · 生成前缀数据并压测

填写模型服务、tokenizer 目录、生成条数、输入和输出长度、并发。共享输入比例填 0 到 1，例如 0.5 表示一半。启动后工作台先生成数据，再向模型发送 token ID。

[13-generated-prefix.yaml](../../examples/workbench/13-generated-prefix.yaml "预览 YAML")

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
