# 设计边界

`perf-benchmark` 把一次运行分为工作负载准备、负载执行和结果处理三个阶段。每个阶段
只消费前一阶段已经冻结的输入，不在执行时重新打开源数据或推导新的候选集合。

```text
Source -> Loader -> Dataset Profile -> Prepared Dataset
       -> Selection -> Prepared Workload -> Trial Allocation
       -> Workload Feed -> Load Engine -> Persisted Result Facts
```

## 准备

Dataset Profile 把来源记录归一化为 canonical records。Prepared Dataset 只发布
`canonical_records.parquet`、`normalization_rejections.parquet` 和 `metadata.json`。
它包含完整选择范围和 Population Count Ledger，但不包含 SQLite、Selection artifact 或
运行时 Session 状态。

Selection 对完整 Execution Sequence 做固定顺序的筛选、配额和截断。它是从冻结的列式
事实重建的逻辑关系；Selection 的可审计事实（策略、需求、数量和 identity hash）写入
Prepared Workload metadata 和 Result Facts，不发布候选清单或数据库。只有需要输入 token
范围时才为对应 Prepared Dataset 构建可复用的 columnar token facts。

Prepared Workload 是执行唯一的数据入口。它原子发布 `units.parquet`、`turns.arrow`、
`metadata.json` 和选中媒体。每个 Unit 的 rank、Turn offset 与 ordinal 固定；物化失败或
取消时 staging 会被删除。

## 执行

`WorkloadFeed` 仅打开 Prepared Workload，按 `prefetch_units` 与 `prefetch_mb` 的双重上限
流式读取 Unit，并通过内存映射的 Arrow Turn 位置读取请求模板。Load Engine 不会打开
Dataset Profile、Prepared Dataset、token facts、Selection scratch 或原始资源。

所有 Trial mode 进入 `LoadEngine.run_trial()`。Logical Request 是一次已分配的 Turn；retry
创建新的 Attempt，但不改变 Logical Request、已记录上下文或分配 rank。Session 同时最多
运行一个 Turn；Active Session Window 限制 Waiting 与 Running 的总数，ready selection
决定下一条可运行 Session，不改变 Session 内的 Turn 顺序。

Recorded snapshot 按记录发送每个 Turn。live-text-continuation 仅允许纯文本 user/assistant
Session，并只在成功后追加实际 assistant 文本。结构化 tools、tool results、媒体或动态
system 内容不能进入 live continuation。

## 结果

SQLite 仅用于 Persisted Result Facts、投影和可重试的导出/同步。Run、Trial、Session、
Logical Request、Attempt、生命周期和诊断事实不保存请求正文、响应正文或凭据。报告和
投影只读取这些事实，不重新打开任何准备产物。

## 可复现与资源限制

相同的输入、effective configuration、Global Seed、资源身份和依赖版本必须产生相同的
Projection、Selection、Allocation、随机 ready order 与 artifact identity。准备期使用
Arrow batches 与 DuckDB 的进程内查询；执行期受 feed、active session、in-flight、队列和
worker 上限约束。成功、失败和取消都会清理临时产物。
