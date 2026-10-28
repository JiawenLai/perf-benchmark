# 示例导航

如果你是第一次使用 perf-benchmark，不要从本目录任选 YAML。先按 [部署、使用与操作手册](../docs/user-guide.md) 完成 Mock 首跑，再按需求选下表。

| 你要做什么 | 推荐文件 | 说明 |
| --- | --- | --- |
| 第一次 Mock 首跑 | `scenarios/02-sweep-single-longbench.yaml` + `run.py --smoke` | 合成数据在仓库内；mock 使用 `scenarios/fixtures/tokenizer`。`--real` 才使用 YAML 中的模型 tokenizer。检查脚本是仓库根目录的 `bash scripts/smoke-first-run.sh`。要让 `:8088/#/runs` 列出这次 Run，用 `bash deploy/benchmark/deploy.sh smoke`，不执行 `bash deploy/observation/deploy.sh up`。官方数字在 `http://127.0.0.1:8088/#/runs`，不在 `/grafana/` |
| M2 三套场景包 | [docs/m2-scenario-packs.md](../docs/m2-scenario-packs.md) | Chat（`gsm8k-openai.yaml` + ShareGPT 样本）、LongBench sweep、Embedding/Rerank；列出可打开路径和命令 |
| 第一次连真实 OpenAI-compatible 服务 | `quickstart-openai.yaml` | 先按主手册第 3 节下载本地 GSM8K 并改绝对路径；最小单轮、固定并发、无 Observation。没有真实服务时不要运行，回到手册第 2 节或 `deploy.sh smoke` |
| 查所有参数 | `config-reference.yaml` | 参数字典，不是建议直接运行的最小配置。开环 `prefetch` 与 `sweep.kind: guidellm` 见 [GuideLLM prefetch 与 rampup](../docs/guidellm-prefetch-rampup.md)；`system_prompt` 见 [AIPerf raw payload 与 system prompt](../docs/aiperf-raw-payload-system-prompt.md) |
| OpenQA + Ollama | `openqa-ollama.yaml` | 包含当前开发机的数据/tokenizer 路径，复用前必须修改 |
| GSM8K | `gsm8k-openai.yaml` | GSM8K normalization |
| ShareGPT recorded 多轮 | `sharegpt-recorded-openai.yaml` | 用数据集助手答案续接历史 |
| HF Mooncake 轨迹 | `mooncake-hf-trajectory.yaml` | 一条轨迹按 assistant 边界拆成 recorded chat 前缀；不是 FAST'25 hash-512 |
| OpenAI messages/SWE 快照 | `swe-openai-messages.yaml` | 只回放消息快照，不执行 SWE 工具 |
| 非流式与 Trial 参数覆盖 | `openqa-non-stream.yaml` | 演示 `trial.before_start` Hook |
| 概率 retry/cancel | `openqa-probability.yaml` | 诊断或场景测试，非新手首跑 |
| 固定触发取消 | `openqa-output-cancel.yaml` | 取消语义验证 |
| Goodput/SLO | `openqa-slo.yaml` | YAML `goodput.rules` 写出 `goodput_rate` / `goodput_percentage`。CLI `run CONFIG --goodput ttft:<ms> tpot:<ms> e2el:<ms>` 另写 `request_goodput` / `slo_attainment`，不改 TTFT/ITL/TPOT/E2E 公式 |
| 单轮 RPS SLO 搜索 | `openqa-rps-slo.yaml` | 恒定开环、按时间停止、循环数据集；先修改路径、服务和阈值。三个 validity 条件必须完整配置；施压不足不会成为服务失败上界 |
| 闭环稳态压力 | `ramp-hold.yaml` | 并发 ramp → hold；先起 Mock。全窗口与稳态窗口一起看 |
| Sweep、开环、多轮、20 分钟、7 天 | `scenarios/` | 先阅读 `scenarios/README.md`；长时间配置不要直接试跑 |
| 独立 Observer | `observation/` | 只在需要 Observation/Trace 时使用 |
| 离线数据集工具 | `corpus/` | `dataset stats/generate/compare`，不是 Run Pipeline |
| 合成 string/tokenid 与 PrefixLen | `corpus/string.yaml`、`corpus/tokenid.yaml`、`corpus/prefix-hit-rate.yaml`、`corpus/prefix-hit-rate-blocks.yaml`、`corpus/run-prefix.yaml`、`corpus/tokenid-tokenize-prompt.yaml`、`corpus/run-tokenize-prompt.yaml` | 先 `dataset generate`，再 `run` 生成包。文本 tokenid 走 chat；`tokenize_prompt: true` 用 completions 整数 prompt。`block_size` / `dp_size` 见 [离线负载](../docs/offline-workloads.md) |
| Responses reasoning 与 Rerank usage 协议样本 | `protocol/` | 流式/非流式 reasoning 事件和 `/v1/rerank` usage；先读 `protocol/README.md` |
| 指标 telemetry JSON 挂载 | `telemetry/` | 附加 Exporter，把 trial overall 指标挂成 JSON；先读 `telemetry/README.md` |
| 生命周期 Hook 观察 | `hooks/` | 后台观察 `run.completed` 并写成 LifecycleNote；先读 `hooks/README.md` |
| AgentX causal sticky | `trace-causal.yaml` | SPAWN 用自己的 `correlation_id` 钉 worker。`parent_correlation_id` 只是直接父分支，不是 FORK。JOIN 只表示父是否等待。见 [生产 Trace](../docs/production-traces.md) |

正式命令始终是：

```bash
uv run perf-benchmark run <config.yaml>
```

`scenarios/run.py` 是为 Mock/Smoke 演示提供的 wrapper：它会启动 Mock、覆盖部分地址并生成临时结果路径。它不是生产运行入口。
