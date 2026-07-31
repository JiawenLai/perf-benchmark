# 可复制的压测配置示例

这个目录面向“先复制，再改几个值就开测”的使用方式。每个 `.toml` 都是完整配置，可以单独通过配置模型校验。

## 最快使用

```bash
cp docs/examples/01-workloads/fixed-concurrency-smoke.toml my-case.toml

# 至少修改 target.base_url、target.model、dataset.path
uv run perf-benchmark validate --config my-case.toml
uv run perf-benchmark run --config my-case.toml
```

相对路径按 TOML 文件所在目录解析。复制到其他目录后，请重新确认 `dataset.path`、`dataset.work_dir` 和 `results.database`。不要把真实 API key 或 MySQL 密码提交到 Git。

## 目录怎么选

| 目录 | 适合从哪个问题出发 |
|---|---|
| `01-workloads/` | 我要选固定并发、固定 RPS、历史回放或会话模式 |
| `02-datasets-protocols/` | 我的接口是 chat、completions、embedding、rerank 或多模态 |
| `03-sampling/` | 我要用 Selector 链做首 N 条、随机优先级、用户配额或 token 过滤 |
| `04-sweep-quality/` | 我要扫并发、搜容量、预热或配置 goodput/SLO |
| `05-output-metadata/` | 我要记录环境信息，或配置 Results Reporter/Exporter/Sink |
| `06-scenarios/` | 我已经知道要测冒烟、峰值吞吐、在线 SLO、长上下文或多轮对话 |
| `07-legacy-cli-migrations/` | 我手里还有旧版 `dynamic` 命令，想按原场景迁移 |
| `assets/` | 合成 token 数据所需的可直接修改 manifest |

`02-datasets-protocols/` 还包含 MindIE/KTS/Mistral 协议变体、Arrow/XLSX/HuggingFace、本地 tokenizer 和合成多轮会话示例。`01-workloads/` 覆盖 zero/fixed/uniform/exponential/lognormal/recorded-gap/arrival-gap think time；`04-sweep-quality/` 覆盖 reuse/disjoint、并发倍数数量、Adaptive 最差路径预留、length-pair、预热和 all/any 质量逻辑。

`assets/synthetic-pg1184.json` 和 `assets/synthetic-shakespeare.json` 展示如何使用内置的两个 TXT corpus。源码工作区和 Docker 镜像都使用项目根目录 `repository/datasets/` 这一处权威资源目录，因此示例 manifest 不需要按运行方式改路径。

## Workload 覆盖表

| 模式/变体 | 示例 |
|---|---|
| 固定并发，数据耗尽停止 | `01-workloads/fixed-concurrency-smoke.toml` |
| 固定并发，限时循环数据 | `01-workloads/fixed-concurrency-duration-cycle.toml` |
| 固定间隔 RPS | `01-workloads/request-rate-deterministic.toml` |
| Poisson RPS | `01-workloads/request-rate-poisson.toml` |
| Gamma 突发 RPS | `01-workloads/request-rate-gamma-bursty.toml` |
| 历史时间回放 | `01-workloads/historical-replay.toml` |
| 固定活跃会话 + 录制上下文 | `01-workloads/fixed-active-sessions-recorded.toml` |
| 固定活跃会话 + 实际回答上下文 | `01-workloads/fixed-active-sessions-actual-output.toml` |
| 历史 turn 间隔 | `01-workloads/fixed-active-sessions-historical-think-time.toml` |
| 加权 ready/new 会话准入 | `01-workloads/session-rate-weighted-admission.toml` |
| 独立固定会话到达率 | `01-workloads/session-rate-fixed-session-arrival.toml` |
| 历史会话到达 | `01-workloads/session-rate-historical-session-arrival.toml` |

## 使用建议

1. 先用 smoke 配置确认协议、数据和鉴权正确。
2. 再选 workload 或完整场景，不要一开始就把 RPS/并发调得很高。
3. 正式对比时固定 dataset、Selector/Orderer seed、target 参数和 metadata。
4. 开环模式的 `max_in_flight_requests` 是客户端保护上限，不是目标 RPS。
5. `cycle` 会重复样本，只适合限时持续施压；数据代表性测试使用 `stop`。

字段的完整语义仍以 [`configuration/`](../configuration/overview.md) 和生成的 JSON Schema 为准。
