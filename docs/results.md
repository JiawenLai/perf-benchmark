# 结果

本地结果以 SQLite 为唯一事实源。当前 schema 是 `perf-benchmark-results-v11`。

## 生命周期

```text
Load Execution
  -> raw Run / Trial / Request / Attempt / Session / Event facts
  -> Trial Result Projection
  -> Run Projection
  -> Console / Export / MySQL
```

原始事实和派生指标分开保存。投影失败不会发布半成品指标；重新投影或重新导出不需要重新压测。

## 核心事实

- Run 与冻结配置/组件身份。
- Trial、warmup/measured phase 和 allocation。
- Logical Request 与每次 Attempt。
- Session、Turn、arrival、Permit、retry 和终态。
- 流式时间点、token usage、错误和诊断。
- versioned metric points、质量结论和后处理执行记录。

prompt、响应正文和凭据默认不作为性能事实持久化。

## 指标组

| 组 | 主要指标 |
| --- | --- |
| 负载 | offered、admitted、succeeded、failed、rejected、expired、success rate、RPS、goodput、token throughput |
| 延迟分布 | TTFT、TPOT、ITL、E2E、input/output tokens、prefill/decode throughput |
| Session | duration、completed turns、first/subsequent turn TTFT、Session success rate |
| 运行健康 | target/actual concurrency、active sessions、retry、event-loop/feed/connection/result queue 诊断 |
| Cache | cached/new prompt tokens、request hit rate、token hit rate |

分布指标可生成 N、eligible N、均值、标准差、截尾均值、P1/P5/P10/P50/P90/P95/P99、min/max；部分吞吐和 TPOT 还提供 harmonic mean 或 token-weighted mean。

## 导出

```bash
uv run perf-benchmark export --db results.db --run-id RUN_ID --format html --output run.html
uv run perf-benchmark export --db results.db --run-id RUN_ID --format csv --output run.csv
uv run perf-benchmark export --db results.db --run-id RUN_ID --format requests-csv --output requests.csv
uv run perf-benchmark export --db results.db --run-id RUN_ID --format xlsx --output run.xlsx
```

多 Run 对比使用 `--run-ids`，可以结合 `--group-by-run-tag` 和 `--run-tags`。

## MySQL

配置 `results.sinks: [{kind: mysql}]` 后，Run projection 生成 outbox，再由后处理投递。连接信息只从 `PERF_MYSQL_*` 环境变量读取。失败项可用 `sync` 重试，不会改写 SQLite 原始事实。
