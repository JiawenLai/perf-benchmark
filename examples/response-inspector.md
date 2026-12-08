# OpenQA 直连 Router 检查回答

用 [示例 YAML](response-inspector.yaml) 启动一次测试。将 `executor.settings.base_url` 设为 Router 地址，填写被测模型与 tokenizer。将 `response-inspector` 的 `url` 和 `modelid` 设为评判服务地址和模型，并在启动环境中配置 `DEEPSEEK_API_KEY`。评判服务会收到回答全文，请使用获准处理这些内容的服务。

```bash
uv run perf-benchmark run examples/response-inspector.yaml
```

工作台可在固定并发场景的高级选项中打开 Response Inspector。命令行和工作台都由任务自动启动接收进程和检查进程，无需另设代理、端口、Trace 或 Observation。其他场景可以复制示例的 `body_store` 和 `response-inspector` 配置。关闭时移除这两项。独立的 `response_quality` 检查也需要独占原生正文句柄，同一 Run 只能选择一种。

## 一条回答怎样处理

1. Executor 直接请求 Router，采集单候选可见文本。SSE 收流会多一次正文复制。响应结束后移交原生句柄，发压路径不等待落盘或 Judge。Trial、Turn、Attempt 编号一起传递，重试单独计数。
2. 后台线程每次最多读取 64 KiB，编码后经仅本机可用的私有接口交给 Saver。Saver 按 Attempt 保存 UTF-8 正文和索引。Inspector 按空闲并发数向 Saver 领取样本，逐条读盘、独立检查。某条回答检查完成就可以给下一条腾出位置，无需等待同批中最慢的回答。并发由 `concurrency` 控制，范围 1–128，默认 1。
3. Chat 和 Completions 需要正常的 `stop` 结束标记。过滤、截断或缺少结束标记的片段记为未检查，工具调用对应的可见前缀记为不适用，均保留正文且不发送给 Judge。
4. Judge 返回是否有问题和置信度。高于 `confidence` 才自动判定为通过或异常，等于或低于阈值进入人工复核。默认 `delete_after_inspection: true`。每条自动判定在正式 SQLite 事务提交、收到对应回执后才能删除正文。显式设为 false 可保留自动判定样本。
5. 任务结束时先排空发送队列，正常最多等待 15 秒，取消或失败最多 1 秒。随后正常任务按 `drain_timeout_seconds` 等待判定，默认 30 秒。取消或失败跳过等待判定。已落盘的未处理样本继续保留。发送被中断时，尚未落盘的正文无法恢复，计入 `send_interrupted`。

## 存放和删除

工作台将临时文件放在 `runs/<run_id>/response-bodies/`。CLI 在 SQLite 所在目录下使用 `<run_id>/response-bodies/`，若 SQLite 已位于同名 Run 目录，则直接使用其下的 `response-bodies/`。每次使用新目录，不能指定共享正文路径。

- `index.sqlite` 记录临时文件与 Attempt 的对应关系。正式结果、下载和封存文件不含回答正文。
- `bodies/` 存放待处理、不完整、未确认及主动保留的回答。`review/` 存放低置信度和检查出错的回答。复核空间不足时原文件留在 `bodies/`，计入 `review_pending`。
- 删除工作台任务会清除该 Run 目录下的正文和索引。七天明细清理不会代替任务删除，CLI 用户自行管理留存正文。

## 容量与覆盖率

`body_store` 默认单条上限 2 MiB（`max_body_bytes`），原生内存预算 256 MiB（`memory_bytes`），原生采集按单条上限预留。发送队列最多 32 条（`queue_records`）和 32 MiB 实际正文（`queue_bytes`），包含在途项。磁盘预算 `max_bytes` 默认 1 GiB，含索引和事务预留，`max_files` 默认 100000，`review_max_bytes` 默认 256 MiB。

在任务诊断页展开判定可查未检查原因。队列满记为 `incomplete / queue_full`，超长和内存不足分别为 `response_too_large` 和 `memory_budget_exhausted`。发送或写盘失败可查看 `source_coverage` 的 `send_error`、`rejected_capacity` 等计数。检查失败、未检查、待处理都不能算作通过。

收尾后，检查覆盖率等于（自动判定数 + 待复核数）除以已记录的 Attempt 总数。自动问题率只以自动判定数为分母。没有分母时显示未知。运行中读已提交的判定，最终 Attempt 分母在封存前写入。可用[本机对照脚本](../benchmarks/README.md#openqa-响应检查对照)核对检查开销，参见[初测和批处理优化对照](../docs/openqa-inspector-benchmark-2026-12-08.md)。
