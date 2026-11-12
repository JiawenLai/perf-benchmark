# Grafana 正式指标访问

## 回答质量（独立于性能指标目录）

质量主开关默认关闭。启用后，`/api/runs/${run}/response-quality?trial=${trial}` 返回 `enabled`、质量阶段 `phase`、`quality_state` 和按检查器分组的 `items`。汇总中的 `expected_count` 是已提交 Attempt × 配置检查器的预期数；`recorded_count` 是匹配到这些 Attempt 的质量事实数。`missing_count`、`unmatched_count`、`error_count`、`not_applicable_count` 与 `inconclusive_count` 分别保留，不能算成通过。`complete_count` 表示完整检查，不等于通过。`reason_counts` 只含固定原因码及次数。没有检查记录不表示全部通过。

`/api/runs/${run}/response-quality-details?trial=${trial}&turn_id=<id>&attempt_no=<n>&checker_id=rules|judge&status=pass|fail|inconclusive|not_applicable|error&offset=0&page_size=50` 提供独立的已提交 Attempt 质量事实，返回 `items`、`total` 和分页信息。筛选参数可省略；单页最多 1000 条。每条包括身份、检查器版本与配置指纹、状态、完整性、`reason_codes`、`matched`、字符覆盖、检查耗时边界和可选分数，不含响应正文或 judge 原文。明细与请求明细同样在 Run 结束七天后失效；永久摘要仍可读取。看板的质量事实表只展示前 1000 条，需核对全量时按 `offset` 分页。

现有 Run 看板的「1.6 · 回答质量」展示结构化汇总和有界事实。质量 `fail` 不改变 HTTP 或请求执行状态；HTTP 成功也不代表质量通过。质量阶段与 `Run.finished_at`、性能窗口和性能指标目录分开，不要把质量计数作为吞吐或成功率公式输入。诊断面板不是正式结果来源，以上 API 来自 ResultReader 的 SQLite/归档事实。

Grafana 的 `benchmark-results` Infinity 数据源读取只读 Results 服务。Run 页面新增「指标目录结果」表，查询 `/api/runs/${run}/metrics?window=${result_window}`，保留每个已提交点的 `scope`、`scope_id`、`metric`、`statistic`、`value`、`unit`、`availability`、`reason`、`source` 和 Run 完整性 `state`。此表没有固定指标白名单；新增目录指标只要按正式结果链路提交，就能作为 Table 或 Stat 面板的数据。目录声明支持的统计项不保证每个窗口或 Trial 都已有观测值；查询实际持久化值，不用空结果推断零。

在 Grafana 中复制内置「性能测试 / Run」看板，使用新 UID 保存在已有数据卷。选择 Run 与持久化窗口（先查 `/windows`），再复制「指标目录结果」面板；Table 可按 `metric`、`statistic`、`scope_id` 过滤，Stat 选单个点并显示 `unit` 与 `availability/reason`。不要将不同 Trial 的分位数求平均。时间序列只对真正持久化了 10 秒桶的指标使用 `/series?metric=<name>&statistics=<stat>&trial=<id>&from=<unix-ms>&to=<unix-ms>`；查询按 `[start,end)` 相交取桶，80,000 条所选统计点以上返回错误。HM 仅用于请求 prefill/decode throughput。刷新会替换已回填的历史桶。

* `/metrics?window=overall`：正式 Run/Trial 快照，运行中为 `in_progress`，成功封存后为 `final`，失败/取消为 `partial`；仅终态生成的指标在收尾前可能没有记录。
* `/statistics?view=distribution_full|means_all|scalar|compare|groups|repetitions&window=<window>`：格式化的分布、均值、标量、比较、分组和重复实验；`/groups` 还提供结构化分组事实。
* `/windows`：实际持久化窗口、边界和可用性；选中的窗口未记录时保留 `not_recorded`，不改成零。
* `/series`：正式 10 秒曲线，使用 `time`、`end_time`、`value`、`unit`、`availability`、`unavailable_reason` 和 `state`；仅用于已发布 timeline 的指标。
* Prometheus/Tempo：客户端资源、服务和 GPU 诊断，来源与采样条件独立于正式结果。GPU 未配置、无样本、过期或查询失败应保持相应状态；不能回填为正式性能值。

下表从 Standard Metrics 目录生成，列出**支持的**统计项、正式单位和统一查询入口。每行的实际作用域/窗口以 `/metrics` 与 `/windows` 返回的已提交记录为准；`source`、`availability` 和 `reason` 是逐点事实，由 `/metrics` 原样返回。可用时机是「该点被 Metrics/Saver 提交之后」，并受 Run 状态的 `in_progress/final/partial` 限定。目录中的标量或仅收尾值不能冒充实时桶。若换用其他 Metrics Plugin，应以其实际提交结果核对目录能力声明。

| 指标 | 支持统计项 | 正式单位 | 作用域 / 窗口 | 来源、可用性与时机 | Grafana 查询 |
| --- | --- | --- | --- | --- | --- |
| `offered` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `admitted` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `succeeded` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `failed` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancelled` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancellation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `policy_cancelled` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `policy_cancellation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `success_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_qualified` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `offered_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `admitted_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `completed_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `pre_output_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_percentage` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_prompt_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_new_prompt_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_cached_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_completion_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `mean_input_tokens` | `value` | `tokens/request` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `mean_output_tokens` | `value` | `tokens/request` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_new_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_cached_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_completion` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_completion_per_gpu` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_total` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `input_tokens` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_tokens` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `tpot` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, twm` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `itl` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `e2e` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `turn_total_duration` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `time_to_last_output` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `response_drain` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefill_throughput` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, hm, twm` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `decode_throughput` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, hm, twm` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_prefill_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_prefill_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_decode_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_decode_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_total_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_total_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_latency` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_tokens_per_event_estimate` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tok/event` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `speculative_acceptance_proxy` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_duration` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_turns` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_first_turn_ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_subsequent_turn_ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_active_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `retries` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `failed_attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancelled_attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_observable_requests` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_hit_requests` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_observation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_request_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_token_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_query_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_hit_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `successful_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_in_flight_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_active_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `reserved_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_started` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_completed` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_failed` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_completed_turns_total` | `value` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_expected_turns_total` | `value` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_incomplete_count` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_session_rate` | `value` | `sessions/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_session_rate` | `value` | `sessions/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_request_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_request_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `scheduler_lag` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `scheduler_lag_max` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `window_duration` | `value` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_queue_delay` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `request_queue_delay` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_pending_depth` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `request_pending_depth` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `drain_duration` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `demand_limited` | `value` | `boolean` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_success_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
