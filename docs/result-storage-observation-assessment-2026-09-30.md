# 当前结果库体积与 Observation 复核

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

评估对象：`9bcdfa39e5eb60432bbfe357a0b3fe818976de89`，schema 19，2026-09-30。
本轮没有修改生产代码，没有 commit/push。下面区分本轮复测与上一轮已归档结果。

## 结论

当前布局明显降低了永久结果体积；Observation、Trace、结果查询和 TUI 在本轮本地测试范围内正常。
正式结果可以从 SQLite 补读；采样输出事件属于可能丢失的诊断数据，不能从 SQLite 恢复。
真实 Grafana/Alloy/Tempo 部署、C1000/4 容量和一周运行尚未验收，不能作无条件保证。

## 数据库大小

MB/GB 为十进制单位。每个 fixture 请求对应一个 Session、一个 Turn、一个 Attempt，无重试。
页大小 8192、写入批次 100；下表前三行都是本轮复测，最后一行引用上一轮档案。

| 输入及范围 | checkpoint 后 SQLite 主文件 | B/Turn | 证据 |
|---|---:|---:|---|
| 固定 5000 请求，20000 条实体提交输入，不含最终聚合收尾 | 4,431,872 B（4.43 MB） | 886.37 | 本轮 |
| 5000 请求，含完整 Metrics/Run 收尾与正式汇总 | 4,759,552 B（4.76 MB） | 951.91 | 本轮 |
| 100000 请求，含完整 Metrics/Run 收尾与正式汇总 | 85,852,160 B（85.85 MB） | 858.52 | 本轮 |
| 1000000 请求，含完整收尾 | 867,794,944 B（867.79 MB） | 867.79 | 上轮 schema 19，非本轮重测 |

固定 5000 输入与上一轮 schema 19 完全同尺寸。对比已归档 schema 17 的同一固定输入
27,705,344 B，减少 **84.00%**；这不是本轮重新运行旧版本的性能对照。
完整收尾会新增窗口、分组及趋势，因此不能直接将第一行与第二行解释为布局回退。

100000 fixture 的 `turns`、`request_facts`、`sessions`、`attempts` 主表分别占
28.61、15.42、13.83、9.02 MB；合计约 77.9%。剩余包括身份/排序/修订索引、字典和汇总。
主占用仍是全部请求的正式事实，已经不是输出事件序列或通知历史。

100000 fixture 还有以下不同口径的占用：

- SQLite/WAL/SHM 采样峰值 89,608,872 B（89.61 MB），不是永久主文件大小。
- HTML 导出 696,236 B，导出 0.099 秒；只有汇总与趋势。
- 进程 RSS 高水位 497,647,616 B（474.59 MiB），不是数据库磁盘容量。
- Session/Turn/Attempt 各 100000 个，全部补读；请求事实关联与原始时间点核对 0 处不一致。
- 全量补读 302 页、18.818 秒，页面 P99 65.52 ms；这是 Reader 冷重建，未包括 OTLP 网络导出。
- 40 个请求列表位置的最大耗时 223.42 ms；该脚本的 40 样本 P99 字段采用最大值。

本轮 HTTP 联跑末尾 `results.db*` 合计 19,609,384 B / 12300 Turn，约 1594 B/Turn。
该值是文件集合合计，包含可能存在的 WAL/SHM，且真实执行事实、Trace 身份、采样决定与汇总不同；
不与 checkpoint 后的离线主文件尺寸混成一个统一系数。

如果按 100000 fixture 的 858.52 B/Turn 条件外推，1000 req/s 连续七天约 519.23 GB。
这只是该事实结构的永久 SQLite 估算：不包括重试、较宽 metadata、临时聚合、WAL 或诊断后端。
七天诊断保留配置不会自动限制正式 SQLite 的增长，也不是恒定空间承诺。

## Observation 的功能与边界

1. **概要与正式事实恢复**：SQLite 当前行与提交修订号同事务保存；唤醒通知可丢，
   `read_updates` 仍能分页补读。重复、跨页更新、通知失败、当前状态重建、只读 WAL 和结果服务重启均有测试。
2. **计量语义**：Observer 消费 Metrics 已保存的值，不重新定义 E2E/TTFT/TPOT；
   HTTP E2E 覆盖重试和取消，Trace 关闭/开启两种情况都通过。
3. **采样事件**：仅 head-sampled 请求的前 512 个输出事件经有界 datagram 发送；
   拥塞、Observer 退出、截断及后端失败会显示缺失，不改变正式请求结果。
   独立 `observe` 可以恢复概要，无法恢复已经丢失或过期的输出事件序列。
4. **结果查询与 TUI**：经 ResultReader/HTTP 读取，测试覆盖分页、范围、Attempt/Turn 分离，
   TUI 退出不取消 Run。本轮还实际启动了独立 TUI 显示进程。
5. **七天诊断保留**：Prometheus、Tempo、Loki、Pyroscope 均配置为 168h，
   查询窗口也是 168h；测试验证第 2–7 天可查、第 8 天诊断过期、正式结果不随诊断过期。
   这些是配置及固定响应测试，不是实际后端连续运行七天的证明。

### 本轮真实进程 + 本地 HTTP fixture 联跑

原生 Rust HTTP Executor，完整 Metrics/Saver，C100、4 chunks、20 events/s，
5 秒预热、20 秒测量，一轮；同时开启 Observation、1% Trace、结果查询和独立 TUI。

| 项目 | 本轮结果 |
|---|---:|
| 执行 / 压力资格 | succeeded / pass |
| 实际压力 | 98.9457 / 100 |
| 测量窗吞吐 | 490 req/s |
| 最终提交 Turn（包含预热） | 12300 |
| 请求 / 计量 / writer / cleanup 错误 | 均 0 |
| 输出诊断包发送 / 丢弃 | 123 / 0 |
| 导出 Span / 导出失败 / Span 丢弃 | 369 / 0 / 0 |
| Observer 关闭回执 | complete=true，commit_revision=541 |
| 结果服务查询 | 138 次，0 错误；6 个循环最大 374.69 ms |
| TTFT / E2E P99 | 52.114 / 202.363 ms |
| Metrics / Saver 队列峰值 | 308 / 363 |
| Observer / TUI 各自采样 RSS 峰值 | 116.95 / 67.09 MiB |
| 客户端 + Observer + TUI 同时采样 RSS 峰值 | 363.17 MiB |

最后一次 `/metrics` scrape 的 Observer revision 为 522，之后关闭回执为 541 并确认 complete；
运行状态快照 age 为 0.614 秒。说明最终追平，不表示运行中每个时刻均无延迟。
这是单轮功能复核，没有关闭 Observation 的本轮控制组，不能据此宣称性能开销为零。
OTLP 接收端是本地 fixture；结果查询的诊断后端没有返回真实 Tempo 输出事件。

### 尚不能保证的部分

- 本机 Docker daemon 不可连接；两项真实 Alloy 栈测试跳过，未运行真实 Grafana/Tempo/GPU/模型服务验收。
- 上轮 C1000/4 三轮实际压力仅约 584–603，低于 950 资格要求；本轮 C100 pass 不替代此门槛。
- 上轮完整 Metrics+Saver 消费中位数 5908 req/s，仍低于 6500 目标。
- 上轮 Observation + Trace + 结果查询组合使吞吐中位数下降约 9.15%；这是高负载组合成本，
  不能归因给其中单一组件，也不能称为零干扰。
- 上轮百万请求（300 万 Session/Turn/Attempt 实体）冷重建约 188 秒，深分页约 2.6 秒；大 Run 恢复和深分页还需要时间。
- 尚无一周持续运行结果，也没有实际诊断后端七天磁盘容量测量。

上述历史数字与原始记录见[上一轮验收](result-process-separation-2026-09-30.md)。

## 本轮验证和复现

- `uv lock --check`：通过。
- `uv run pytest tests/observation tests/app/test_live_tui.py -q`：168 passed、2 skipped，82.56 秒，无 warning。
- 跳过：`tests/observation/test_stack.py` 的两项显式 Alloy 四信号栈测试。
- 未重新运行全仓测试；生产代码无改动。

```bash
uv run python -m benchmarks.result_storage --requests 5000 --identity-order prepared
uv run python -m benchmarks.result_storage --requests 5000 --streaming --identity-order prepared
uv run python -m benchmarks.result_storage --requests 100000 --streaming --identity-order prepared
uv run python -m benchmarks.client_saturation --scenario full --identity-mode prepared \
  --concurrency 100 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 \
  --observation --trace-mode observe --results-refresh --live-tui --json
```

全部复测输出、文件布局、源码/native 哈希、测试日志和命令已保存到
[原始记录](../benchmarks/reports/result-storage-observation-assessment-2026-09-30.json.gz)。
测试及编译未与 HTTP 测量同时运行；离线存储测量与 HTTP 测量顺序执行。
