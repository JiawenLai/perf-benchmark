# 统计与 Run 报告设计

## 1. 设计结论

本次统计和报告改进沿用三份设计文档的既定边界：

- SQLite 继续作为唯一本地事实库；HTML、console、CSV、XLSX 都是事实库之上的查询视图。
- 请求热路径只写 Run/Trial/Request/Session 事实，不生成 HTML，也不保存重复的“报表行事实表”。
- `ReportQueryService` 只读 Trial 聚合、Run 配置和有界 histogram bins，不读取全部请求到内存。
- `run_id` 是 Run 的唯一标识。每个 Run 只有一个 `run_id`，SQLite 不增加第二套标识列，也不从 metadata 读取 ID。
- Run 报告解析为 `run_id -> aligned trials -> comparison HTML`，复用现有 Run/Trial 查询模型，不新增第二套统计逻辑。

这分别对应 `architecture_refactoring_proposal.md` 的“事实、查询、展示分层”，`dataset_sampling_scheduling_design.md` 的“观测平面不反向改变运行时”，以及 `implementation_blueprint.md` 的 D10、13.4 和“统计、保存、报告共用一个 query model”。

## 2. 指标口径

### 2.1 两端各 10% 截尾均值

对每个指标按值升序排序，同时移除最低和最高各 `floor(n * 0.1)` 个样本，对中间样本求算术平均：

```text
trim = floor(n * 0.1)
trimmed_mean_10pct = mean(sorted(values)[trim:n-trim])
```

该指标用于降低两端离群值对均值的影响。它不是 warmup 过滤；warmup 仍通过 Trial phase 排除，正式主指标只统计 steady 阶段。截尾均值必须与完整 Mean、P95、P99 同时展示，不能替代 SLO 主口径。

### 2.2 Decode 吞吐的两个平均

每个有效请求先计算：

```text
request_decode_tps = (completion_tokens - 1) / decode_seconds
request_tpot_ms = decode_ms / (completion_tokens - 1)
```

报告展示：

```text
arithmetic_decode_tps = mean(request_decode_tps)
harmonic_decode_tps = 1000 / mean(request_tpot_ms)
```

前者让每个请求的吞吐等权，容易受到极高吞吐请求影响；后者先平均 token 时间再取倒数，对慢请求更敏感。因为逐请求 decode throughput 与 TPOT 互为倒数，第二个值可理解为逐请求吞吐的调和口径。

吞吐分布优先关注低尾 P10/P5/P1；延迟分布优先关注高尾 P90/P95/P99。console 和 Trial HTML 已按这个方向区分展示。

## 3. 数据库与查询路径

`runs.run_id` 已经是主键和唯一索引，不需要再增加标识投影列。`metadata` 只保存展示标签，不能改变 Run 标识。这样保持 SQLite 事实表最小化，并避免同一个 Run 同时存在两个名称。

导出路径：

```text
--run-id
  -> runs.run_id 查询 Run 下 completed trials
  -> build_comparison((run_id,))
  -> 读取 trial.summary_json / workload_config_json
  -> 生成自包含 HTML
```

示例：

```bash
perf-benchmark export \
  --db results.db \
  --run-id 4c9d8e... \
  --format html \
  --output run-history.html
```

## 4. 后续建议

1. 增加显式 measurement-window 配置，例如按时间丢弃 steady 开始后的前 N 秒，而不是按“前 20% 请求”过滤；开环压测下按请求序号过滤会改变负载时间权重。
2. 增加 Bootstrap 置信区间或多 Run 的均值/标准差，用于判断两个版本的差异是否超过运行噪声。
3. Run HTML 增加按并发/RPS 的折线图：吞吐、TTFT P95、TPOT P95、decode 低尾分别使用独立纵轴或独立小图，避免双轴误读。
4. 增加饱和点提示：吞吐增幅下降且 TTFT/TPOT 急剧上升时标记 knee point，并与 typed SLA/ACC 搜索结果联动。
5. 增加失败分类、HTTP 状态和 error_code 的 Top-N 图；只聚合计数，不嵌入请求正文或错误中的敏感载荷。
6. 若一个 Run 的 Trial 数量增长到很大，Run 查询应增加时间范围和最大 Trial 数参数；HTML 仍只包含聚合和降采样数据。
