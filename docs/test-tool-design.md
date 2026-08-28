# 设计边界

一次运行分为工作负载准备、负载执行和结果处理。每个阶段只消费前一阶段已经冻结的输入。

```text
Source -> Loader -> Dataset Profile -> Prepared Dataset
       -> Selection -> Prepared Workload -> Trial Allocation
       -> WorkloadFeed -> LoadEngine.run_trial() -> Persisted Result Facts
```

## 准备

Dataset Profile 把来源记录归一化为 canonical records。Prepared Dataset 只发布 `canonical_records.parquet`、`normalization_rejections.parquet` 和 `metadata.json`。Selection 对完整 Execution Sequence 做固定顺序筛选；可审计事实写入 Prepared Workload metadata 和 Result Facts。Prepared Workload 原子发布 `units.parquet`、`turns.arrow`、`metadata.json` 和选中媒体。

## 执行

`WorkloadFeed` 仅打开 Prepared Workload，按 `prefetch_units` 与 `prefetch_mb` 流式读取。Load Engine 不打开 Dataset Profile、Prepared Dataset 或原始资源。所有 Trial mode 进入 `LoadEngine.run_trial()`。Logical Request 是一次已分配的 Turn；retry 创建新 Attempt，不改变 Logical Request 或分配 rank。Permit 表达准入。Session 同时最多一个 Turn；`ready_selection` 决定下一条可运行 Session。

## 结果

SQLite schema `perf-benchmark-results-v12` 只存 Persisted Result Facts、投影和可重试导出/同步。不保存请求正文、响应正文或凭据。报告只读这些事实。

## 可复现与资源限制

相同输入、effective configuration、Global Seed、资源身份和依赖版本必须产生相同的 Selection、Allocation 与 artifact identity。准备期用 Arrow batch 与 DuckDB 进程内查询；执行期受 feed、active session、in-flight、队列上限约束。
