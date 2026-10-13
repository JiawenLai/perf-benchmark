# 结果消费：转换路径审计与中间容器消除

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 范围和结论

本轮以 `5f219c77` 加上一轮已验收、尚未提交的 HTTP runtime 隔离改动为起点。所有 HTTP 对照使用同一个 native 二进制，只切换 Metrics 组装与 SQLite 编码代码。没有重新引入结果进程。

删除了两个不必要的中间形态：

1. Metrics 将已冻结的 metadata、usage、plan 解冻为 dict/list，再交给 Saver 重新冻结。现在直接引用已隔离的事实内容。
2. SQLite 在编码前递归构造整棵普通 dict/list 树。现在直接校验原快照，orjson 访问某个不可变容器时才适配该容器，不预建第二棵递归树。

三轮离线结果链路中位吞吐提高约 10.0%；C1000/4 HTTP 全链路中位吞吐仅提高约 3.3%。保留的是消除冗余转换且未观察到稳定吞吐回退的实现，**不把结果称为完整 HTTP 路径达到 10% 性能收益，更不称为 C1000 压力合格**。

## 转换链逐项说明

| 边界 | 输入 → 输出 | 为什么存在 | 本轮处理 |
|---|---|---|---|
| 协议解析 | HTTP/SSE JSON → Rust Outcome | 协议字段、usage 和原始读取时间戳 | 保留；不属于 SQLite JSON 编码 |
| PyO3 交接 | Rust Outcome → Python NativeResult | 将一次 Attempt 的终态值交给 Python | 保留；不经整个结果对象的 JSON 往返 |
| 公共执行契约 | NativeResult → AttemptResult / ResponseTrace | 屏蔽具体原生执行器、关联 Attempt、取消结果与请求事实 | 保留；samples 的 list→tuple 属于此边界，本轮未修改 Executor |
| Metrics 入口 | 可变执行对象 → 冻结 MeasurementFact | 后台消费前隔离对象后续变更 | 保留；不能把可变对象直接入队 |
| Metrics Backend | MeasurementFact → MetricUpdate | 指标公式、窗口、聚合与 identity 关联 | 保留；本轮不改公式或 DuckDB 聚合 |
| Metrics Host | 事实与指标 → ComputedResultBatch | 将计算结果与 Attempt/Turn/Session 身份关联 | **删除 metadata/usage/plan 的解冻、浅拷贝** |
| Saver Host | ComputedResultBatch → ResultRecord | 新计算的 measurements / MetricValue 仍可能可变，写线程前必须隔离；供任意 Saver Plugin 消费 | 保留；不让核心依赖 SQLite 编码 |
| SQLite 行适配 | ResultRecord → 按 SQL 列顺序的 tuple | 参数绑定、外键顺序及表分组 | 保留；该 tuple 不复制嵌套正文或 JSON 树 |
| SQLite 嵌套值适配 | MappingProxy/tuple/dataclass → 完整 dict/list 树 | 旧实现让 JSON 编码器认识容器 | **删除整树物化，改为编码器逐容器适配** |
| SQLite 编码 | 嵌套字段 → UTF-8 bytes → TEXT | 当前 schema 中 metadata、measurements、metrics 等是 JSON TEXT；标量仍直接绑定 | 保留一次编码；bytes.decode 用于保持 TEXT 存储契约 |
| ResultReader | SQLite JSON TEXT → 公开结果投影 | 离线报告与增量观察读取 | 保留；不在每次写入时读取或解码 |

`ComputedResultBatch` 与 `ResultRecord` 的外形接近，但不能仅凭外形相似删除后者：前者包含新生成的可变测量/指标对象，后者承诺递归不可变且与具体 Saver 无关。新增测试继续检查隔离和不可变性。

另有独立的 JSON 使用：请求正文、SSE 协议解析、live Session continuation。continuation 在 Rust/Python 间以 JSON bytes 交接，用于后续 Turn；它不是 SQLite 结果正文。本轮未把这些用途与结果持久化混为一谈。

## 为什么仍保留 JSON 和校验

当前 SQLite schema 使用 JSON TEXT 保存可扩展的嵌套指标和 metadata；直接插入 Python dict 不符合存储契约。主键、状态、时间戳、计数等标量不是全部先转 JSON 再写库。

保留的校验包括：非有限浮点数拒绝、字符串长度上限、字串键、正文/凭据字段拒绝、不支持类型拒绝。尤其不能让编码器把 NaN 悄悄编码为 null。排序也保留，确保不同容器表示的相同终态得到相同 JSON，避免触发虚假的终态冲突。

适配使用现有 orjson 的 `default`、`OPT_SORT_KEYS` 和 `OPT_PASSTHROUGH_DATACLASS`，没有新增包、JSON 协议、兼容层或 migration。MappingProxy 使用自身的浅复制接口，元组由编码器直接处理；NamedTuple 等需要适配时只转换当前容器。[orjson 官方文档](https://github.com/ijl/orjson#serialize)

## 分项诊断

`benchmarks/result_pipeline.py --profile` 新增可选诊断：

- 编码阶段：调用数、墙钟和 writer 线程 CPU 时间。
- SQLite INSERT：调用数、墙钟和 writer 线程 CPU 时间。
- 事务退出（含提交，失败时含回滚）：调用数、墙钟和 writer 线程 CPU 时间。
- 聚合调用剖析：定位 Python 递归、类型检查、快照生成等热点。

CPython 的 profiler 可能采集其他线程，**不把 cProfile 调用表标为单 writer 专属，也不将跨线程 cumulative 时间相加**。SQL 的墙钟/CPU 差值可能包含 GIL、调度或 I/O 等待，不能仅凭差值确定是哪一种。诊断开关会扰动性能，正式对照全部关闭。

10,000 个固定 Session/Turn/Attempt 的诊断回放：

| 阶段 | 旧版墙钟/线程 CPU 秒 | 新版墙钟/线程 CPU 秒 |
|---|---|---|
| 行编码及校验 | 2.594 / 2.549 | 2.070 / 2.051 |
| INSERT | 2.698 / 0.254 | 2.743 / 0.255 |
| 事务退出 | 0.621 / 0.188 | 0.487 / 0.188 |

编码行数分别 30525/30375；额外的窗口记录数量会随回放进度变化，不能把这张诊断表当作逐行完全相同的正式性能评分。入口固定事实均为 90000 条，终态各 10000 个，持久化一致。

旧版调用表中 `_plain` 约 283 万次，`_freeze` 约 283 万次，`isinstance` 约 1221 万次；orjson.dumps 本身约 12 万次、self 时间约 0.064 秒。瓶颈包含编码前的 Python 遍历，不能把它笼统归为 JSON 库慢或 SQLite 写慢。

## 实验和取舍

- 第一版只将 `_plain` 拆成校验和编码适配：单轮回放 4058 req/s，旧版 4331 req/s，未保留该版本。进一步去掉重复容器类型判断，并使用 MappingProxy 的浅复制接口后，再做三轮对照。
- 固定 SQL 配合 `executemany` 的单轮筛查为 4741 req/s，同阶段动态多行 SQL 为 4911 req/s；没有证据支持替换现有写法，已撤回实验改动。`executemany` 是重复执行参数化语句，不是多 writer 并发提交。[Python sqlite3 文档](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.executemany)
- 没有扩大批次、队列或放宽过载失败。Metrics/Saver 各 8192、每批至多 100、首条等待至多 100 ms、单 writer、每批事务不变。
- 没有取消 foreign key、不可变终态检查或变更追踪触发器。没有证据证明其中某项为主导开销，不为更高数字减少可靠性工作。
- 没有新增 checkpoint 线程。当前 SQL CPU 和墙钟差异不足以证明 checkpoint 是主导因素；WAL 可以独立安排 checkpoint，但这还需要单独测量 WAL 大小、提交停顿与读取影响。[SQLite WAL 文档](https://www.sqlite.org/wal.html#performance_considerations)
- TypeSafe 的适用边界仍是离线字段候选判断，不进入精确数值计算、协议解码或结果编码。

## 无诊断的三轮离线回放

相同 30000 请求、270000 条入口事实；旧、新、新、旧、旧、新交替，所有轮次保留。该测试含 Metrics 计算、快照、队列、SQLite 持久化和 flush，不含 HTTP，不能据此宣称 C1000 合格。

| 版本 | 三轮 requests/s | 中位 CPU 秒 | 中位耗时秒 |
|---|---|---:|---:|
| 旧版 | 4105.70 / 3925.73 / 4027.01 | 7.701 | 7.450 |
| 新版 | 4430.61 / 4430.49 / 4477.90 | 6.990 | 6.771 |

吞吐中位数 +10.0%，耗时中位数 −9.1%。每轮 Turn/Attempt/Session 各 30000，与输入一致。

## HTTP 全链路对照

相同 Go fixture，C1000、5 秒预热、20 秒测量；旧、新、新、旧、旧、新交替。基线包含上一轮 HTTP runtime 隔离，因此不能拿上一轮更早的共享 runtime 数字作为本轮基线。

| 轮次 | req/s | CPU 秒 | RSS MiB | TTFT P99 ms | E2E P99 ms | Metrics/Saver 峰值 | 压力资格 |
|---|---:|---:|---:|---:|---:|---|---|
| 1 旧版/4 chunks | 1866.15 | 25.55 | 467.55 | 54.68 | 219.80 | 7340/4258 | indeterminate |
| 2 新版/4 chunks | 1837.45 | 24.75 | 453.05 | 57.33 | 212.12 | 7519/4068 | indeterminate |
| 3 新版/4 chunks | 1928.05 | 25.80 | 517.81 | 53.04 | 209.00 | 7443/4344 | indeterminate |
| 4 旧版/4 chunks | 1844.10 | 24.90 | 507.70 | 55.62 | 210.06 | 7497/4370 | indeterminate |
| 5 旧版/4 chunks | 1863.90 | 25.64 | 481.17 | 55.25 | 209.58 | 7517/4118 | indeterminate |
| 6 新版/4 chunks | 1925.85 | 25.31 | 479.12 | 54.04 | 209.07 | 6722/4208 | indeterminate |
| 7 旧版/64 chunks | 300.00 | 10.75 | 351.61 | 55.94 | 3217.28 | 3232/2650 | pass |
| 8 新版/64 chunks | 300.00 | 10.64 | 393.81 | 51.45 | 3201.74 | 3333/2660 | pass |
| 9 新版/4 chunks，120 秒 | 1648.23 | 136.06 | 918.80 | 54.71 | 209.90 | 7595/4796 | indeterminate |

C1000/4 的三轮中位数：1863.90 → 1925.85 req/s，+3.3%；CPU 25.55 → 25.31 秒；RSS 481.17 → 479.12 MiB。收益有限，不能宣称 HTTP 完整流程显著提速。64 chunks 仅一对控制；新版该轮 RSS 更高，不由单轮推出内存改善结论。

120 秒新版正常完成，实际压力约 423.98，仍未达标；RSS 高水位接近 919 MiB，不能宣称长时间内存平台已经稳定。九轮均无 fatal、writer error 或 accuracy error，最终提交 Turn 数等于成功数。CPU/RSS 为 harness 记录的客户端开销，不含 Go fixture；性能测试未与 pytest/编译并行。

剩余瓶颈需要在请求完成→结果发布→Session/资源清理→再次准入路径上分段测量。消费者优化没有使目标压力合格，不能据本轮数据直接认定下一处瓶颈属于 SQLite 或调度器。

## 复现和证据

```bash
uv run python -m benchmarks.result_pipeline --requests 30000
uv run python -m benchmarks.result_pipeline --requests 10000 --profile
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --warmup 5 --duration 20 --chunks 4 --repetitions 3 --json
```

原始输出、失败/撤回实验说明、对照脚本、源文件快照、native/source SHA256 和验证日志见 `benchmarks/reports/result-consumption-2026-09-29.json.gz`。报告由测试产物派生，不创建另一套正式 Run 结果事实。

## 功能验证

- `uv lock --check`：通过，81 packages。
- `uv run --no-sync pytest --cov --cov-config=tests/executor/coverage.ini -q`：1188 passed、47 skipped，308.62 秒；执行链覆盖率 93.99%，无 warning。
- Ruff 与 `git diff --check`：通过。
- 新增真实 SQLite 用例验证不可变嵌套值、dataclass、NamedTuple、Unicode 和确定的 JSON 字节；继续覆盖 NaN、非法键、凭据/正文、超长字符串及已提交结果保留。
- Metrics 测试验证原始对象后续修改不污染事实、输出 metadata 保持不可变；回放测试覆盖批次边界、诊断开关和临时编码拦截恢复。
- 本轮核心行数没有净增加；计入上一轮未提交 HTTP 改动后仍为 9924。未修改 Rust，上一轮的 Cargo/debug/release/fmt/Clippy 结果不作为本轮重新运行的声明。
- 真实模型服务和显式外部集成仍按条件跳过。代码未 commit 或 push。
