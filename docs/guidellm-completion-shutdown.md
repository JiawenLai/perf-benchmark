# GuideLLM 收尾竞态：HTTP 200 起点不是完整收口

对照适配器在 GuideLLM 进程里补上最后一条更新的交接，并单独判定测量是否完整。不改 GuideLLM 的指标公式，不补请求，不补 token。

## 已记录的 15/16

vLLM 上 GuideLLM 原始 GSM8K C1 两组，以及修正 EOS 之后补充的随机 C1 R1、GSM8K C1 R1/R2，原生导出是 15/16。首轮 GSM8K C1 进程 exit 0，`processing_requests=1`，正式输入 1106 / 输出 1920。同时段服务日志有 16 条 HTTP 200 **流启动**。这些事实见：

- `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`（约 L98）
- `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`（未解决行「GuideLLM 少收口 1 条」）
- `benchmarks/real_serving_validation_2026_10_28/guidellm_final_update_review.md`

审查里的源码候选是：`received_callback` 在最终 tuple 入队之前设置 `shutdown_event`；`request_updates` 在 `TimeoutError` 且 shutdown 已置位时直接 break，并假定已经全部 yield。当时没有运行时线程顺序。两机一次时钟读数差约 5.53 s，所以这里的顺序证据只用 `time.monotonic_ns`，不用未经校准的绝对时间当请求延迟。

原先的 `ignore_eos` 泄漏已经在补充轮修过。15/16 在那之后仍在。这里不重做 EOS，也不在 usage 缺失时编造 completion token。

原始 15/16 原生报告保持不动。新的复现写到调用方给出的新目录，不写 `benchmarks.json`。

## 顺序证据

`benchmarks/cross_tool_runners/guidellm_completion.py` 用两个线程重放该窗口，`max_requests=16`、流式、自然 EOS、空 warmup/cooldown：

- 不 drain：consumer 在 shutdown 之后的 timeout 上 break，**然后** receive 才把最后一条放入队列。导出 15，最后一条已交出的状态里 `processing_requests=1`，进程退出码按正常结束记 0，HTTP 200 起点仍是 16。判定为未完成。
- drain：同一窗口里 consumer 继续取队列，直到 receive 停止且缓冲为空。导出 16，`processing_requests=0`。多出来的那一条是迟到的入队，不是新造的请求。`token_counts` 保持 null。

两条路径都写 `completion-order-trace.jsonl`。事件带 `seq`、`mono_ns`、`thread`、`event`。

```bash
python benchmarks/cross_tool_runners/guidellm_completion.py --output /tmp/guidellm-handoff-legacy --requests 16
python benchmarks/cross_tool_runners/guidellm_completion.py --output /tmp/guidellm-handoff-drained --requests 16 --drain
```

本环境没有当时的 vLLM 服务和 GuideLLM checkout，因此没有新的 GSM8K 原生 `benchmarks.json`。上面的一对目录是同一 max_requests=16 / 自然 EOS / 流式合同的可重复失败→修复证据，不是把 15 改写成 16 的原生报告。

## 真实 GuideLLM 进程

`guidellm_aiperf.py` 仍设置历史配方里的 `GUIDELLM__MAX_WORKER_PROCESSES=1` 和 `GUIDELLM__MP_POLL_INTERVAL=1`。poll 间隔不是 drain。子进程额外得到：

- `PERF_BENCHMARK_GUIDELLM_COMPLETION=1`
- `PERF_BENCHMARK_GUIDELLM_COMPLETION_TRACE=<output>/completion-order-trace.jsonl`
- `PYTHONPATH` 指向 `guidellm_completion_site/`，只给这个进程

`sitecustomize` 在 `guidellm.scheduler.worker_group` 导入时包装 `request_updates`：上游生成器返回之后，再从 `buffer_receive_queue` 取出 shutdown 之前没交出的更新，并包装 `received_callback`，记下 shutdown 发生在 callback 返回（也就是入队）之前。默认再等 `PERF_BENCHMARK_GUIDELLM_DRAIN_WAIT_SECONDS`（5 秒）。超时只记 `drain_wait_expired`，不补一条成功。

进程的 exit code 仍是 GuideLLM 自己的退出码。旁边的 `completion-verdict.json` 只读 `benchmarks.json`。

## 完整性

比较 harness 对 GuideLLM 同时要求：

- 导出成功数等于计划请求数，且结束时 `processing_requests=0`。大于 0 就是测量未完成。
- 进程 exit 0 本身不是完整 SSE 消费，也不是 16/16。
- `http200-stream-starts.json` 里的 HTTP 200 流启动数不是完整收流，也不是导出成功数。数目即使与成功数相同，也不拿它当证明。
- 要判通过，目录里还要有顺序轨迹：要么是上面的 handoff 事件，要么是真实进程里的 `worker_group_patched` 与 `request_updates_return`。只有 16/16 和 exit 0、没有这条轨迹，测量状态是 indeterminate。
