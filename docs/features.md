# 功能清单

本清单只列当前实现中可用的能力，不包含路线图。

## 命令与交互

- [x] `run`：执行一个 Benchmark Definition。
- [x] `stats`：准备数据并生成分布统计，可输出 HTML。
- [x] `export`：从 SQLite 导出单 Trial、单 Run 或多 Run 对比。
- [x] `sync`：重试投递待处理的 MySQL outbox。
- [x] `observe`：scrape Chassis Observation Exposition（`/metrics`）查看 Load Engine 自身观测。
- [x] `web`：启动本地 Web 控制面，创建、查看和恢复 Run。
- [x] `tui`：TTY 上的 TUI Host；输入 `/` 列出内置指令；Catalog 引导、`/save`、Exposition scrape 与 unofficial AM；正式表来自 Projection。
- [x] YAML Benchmark Definition、`--set PATH=VALUE` 覆盖，以及合同路径 Direct CLI（`run` 与 `tui` 共用）。
- [x] 严格字段校验；未知字段直接失败。

## 负载模型

| Trial kind | 用途 |
| --- | --- |
| `closed-loop` | 固定并发；请求完成后补充下一条 |
| `open-loop` | 按 deterministic、poisson 或 gamma 到达率发放请求 |
| `historical` | 按记录时间缩放回放生产流量 |
| `fixed-active-sessions` | 维持固定活跃 Session 数，按 think time 推进 Turn |
| `session-request-rate` | 以请求速率驱动 Session Turn，并限制活跃 Session 与 in-flight |

同时支持：多 concurrency point、repetition、warmup、候选分配复用/隔离、超时边界、retry、固定 sweep stop 和 SLO 自适应并发搜索。

## 数据输入与准备

- [x] 本地 JSON、JSONL、CSV、XLSX、Parquet、Arrow（Loader Plugin 按后缀自动分派）。
- [x] 目录批量发现同格式文件。
- [x] Hugging Face 与 ModelScope Loader Plugin；对应依赖按需安装。
- [x] `tokenizer-random`、`text-token-random`、`empirical-random` 合成数据。
- [x] constant、uniform、normal、lognormal、poisson、zipf、weighted、mixture 长度分布。
- [x] Prepared Dataset 缓存与 run-scoped 模式。
- [x] 输入 token 范围 selection、user quota、固定 seed。
- [x] request view 与 session view；完整 Execution Sequence 原子选择。
- [x] image、audio、video locator 和媒体大小/数量边界。

内置 Dataset Plugin（Profile 身份，`-dataset` 后缀；`sharegpt-multi` → `sharegpt-dataset`；由 Chassis Profile 目录自动注册，工厂只编译配置）：

`openai-messages-dataset`、`openai-conversation-dataset`、`openai-completions-dataset`、`openai-embeddings-dataset`、`openai-rerank-dataset`、`openai-audio-dataset`、`production-trace-dataset`、`field-map-dataset`、`swe-dataset`、`alpaca-dataset`、`gsm8k-dataset`、`humaneval-dataset`、`longalpaca-dataset`、`longbench_v1-dataset`、`mbpp-dataset`、`math500-dataset`、`openqa-dataset`、`sharegpt-single-dataset`、`sharegpt-dataset`、`mt-bench-dataset`、`loogle-dataset`、`generated-dataset`。

## 协议

- [x] OpenAI Chat Completions，流式与非流式。
- [x] OpenAI Responses，包含 reasoning/text 事件处理。
- [x] OpenAI Completions。
- [x] OpenAI Embeddings。
- [x] OpenAI-compatible Rerank。
- [x] OpenAI Audio Transcriptions。
- [x] OpenAI multimodal chat。
- [x] KTS、Mistral Chat、MindIE 变体。
- [x] request headers、timeout middleware、first-output observer。
- [x] Prometheus counter 前后采样诊断。
- [x] 模型预检和 protocol/input capability 校验。

## Session 与调度

- [x] recorded snapshot replay。
- [x] append-actual-output 的纯文本上下文延续。
- [x] zero、fixed、distribution、recorded gap、arrival-gap think time。
- [x] round-robin 与 random ready selection。
- [x] weighted ready/new、固定 Session 到达率、历史 Session 到达策略、活跃窗口补位、供给耗尽 stop/cycle 和 Session reselection probability。
- [x] end-session、skip-turn、abort-trial 错误策略；Logical Request 级 retry。
- [x] Session/Turn 顺序、活跃窗口和 in-flight 分别限界。

## 结果与质量

- [x] SQLite v12 原始事实库，schema id 为 `perf-benchmark-results-v12`。
- [x] Run、Trial、Logical Request、Attempt、Session、arrival、diagnostic 和 metric point 持久化。
- [x] 请求级 chunk/time cancellation facts、独立取消指标和 retry history。
- [x] TTFT、TPOT、ITL、E2E、输入/输出吞吐、RPS、goodput、成功率和 token cache 指标。
- [x] Session duration、turn count、首轮/后续 TTFT、Session 成功率。
- [x] P1/P5/P10/P50/P90/P95/P99、均值、标准差、截尾均值等统计。
- [x] steady occupancy、client health、goodput、SLO 与 Sweep stop 质量判定。
- [x] 可选 Observation Exposition（`quality.observation_exposition` + `observe` scrape `/metrics`）。
- [x] console、HTML、CSV、request-level CSV、XLSX。
- [x] 多 Run 对比与 run tag 分组。
- [x] MySQL 结果投递和离线重试。

## 交付

- [x] Python 包和 `python -m perf_benchmark` 入口。
- [x] 本地 Web UI 与 npm 启动包装。
- [x] Docker 镜像构建。
- [x] Helm chart，包含 amd64/arm64 values。
