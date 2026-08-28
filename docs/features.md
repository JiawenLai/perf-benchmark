# 功能清单

只列当前实现中可用的能力。

## 命令与交互

- [x] `run`：执行一份 Benchmark Definition。
- [x] `stats`：准备数据并生成分布统计，可输出 HTML。
- [x] `export`：从 SQLite 导出单 Trial、单 Run 或多 Run 对比（`html` / `csv` / `requests-csv` / `xlsx`）。
- [x] `sync`：重试 MySQL outbox。
- [x] `observe`：scrape 进程内 Observation Exposition（`GET /metrics`）。
- [x] `web`：本地 Web 控制面。
- [x] `tui`：TTY Host；启动先打印 logo；`/` 列出内置指令；`/save` 才写盘。
- [x] YAML Definition、`--set PATH=VALUE`，以及 `run`/`tui` 共用的合同路径 Direct CLI。
- [x] 未知字段直接失败。

## 负载模型

| Plugin | Trial kind | 用途 |
| --- | --- | --- |
| `fixed-concurrency` | `closed-loop` | 固定并发；完成后补充下一条 |
| `request-rate` | `open-loop` | deterministic / poisson / gamma 到达率 |
| `historical-replay` | `historical` | 按记录时间缩放回放 |
| `fixed-active-sessions` | `fixed-active-sessions` | 固定活跃 Session，think time 推进 Turn |
| `session-request-rate` | `session-request-rate` | 请求速率驱动 Session，限制活跃数与 in-flight |

同时支持：concurrency list、repetition、warmup、候选 reuse/disjoint、超时、retry、sweep stop 和 SLO 自适应搜索。

## 数据

本地 JSON、JSONL、CSV、XLSX、Parquet、Arrow（Loader 按后缀自动分派）；目录；Hugging Face / ModelScope。合成：`tokenizer-random`、`text-token-random`、`empirical-random`。分布：constant、uniform、normal、lognormal、poisson、zipf、weighted、mixture。Prepared 缓存 `reuse` / `run-scoped`。request view 与 session view；完整 Execution Sequence 原子选择。

Dataset Plugin（Profile 身份，工厂只编译配置）：`openai-messages-dataset`、`openai-conversation-dataset`、`openai-completions-dataset`、`openai-embeddings-dataset`、`openai-rerank-dataset`、`openai-audio-dataset`、`production-trace-dataset`、`field-map-dataset`、`swe-dataset`、`alpaca-dataset`、`gsm8k-dataset`、`humaneval-dataset`、`longalpaca-dataset`、`longbench_v1-dataset`、`mbpp-dataset`、`math500-dataset`、`openqa-dataset`、`sharegpt-single-dataset`、`sharegpt-dataset`、`mt-bench-dataset`、`loogle-dataset`、`generated-dataset`。

## 协议

`openai-chat`（流式/非流式）、`openai-responses`、`openai-completions`、`openai-embeddings`、`openai-rerank`、`openai-audio`、`openai-multimodal`、`kts`、`mistral-chat`、`mindie`。支持 timeout、first-output observer、模型预检和 capability 校验。

## Session 与调度

recorded snapshot replay；append-actual-output 纯文本延续；think time（zero / fixed / distribution / recorded gap / arrival-gap）；`ready_selection`（round-robin / random）；加权 ready/new、Session 到达、活跃窗口、耗尽 stop/cycle、reselection；end-session / skip-turn / abort-trial；Logical Request 级 retry。

## 结果与交付

SQLite schema id `perf-benchmark-results-v12`。TTFT、TPOT、ITL、E2E、吞吐、RPS、goodput、token cache、Session 指标；P1–P99 / 均值 / 标准差 / 截尾均值。console、HTML、CSV、requests-csv、XLSX；`mysql-result-sink`；`prometheus-telemetry`；`bottleneck-analyzer`。Python 包、`python -m perf_benchmark`、Docker、Helm amd64/arm64。
