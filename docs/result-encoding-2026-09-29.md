# 结果表示与 SQLite 页面布局优化

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 本轮边界

先提交上一轮诊断与完整验证记录：`adc91ef2`。该提交作为本轮对照，独立 baseline worktree 使用相同 Python 环境和相同 native 二进制；当前工作区是候选。没有自动提交本轮新改动。

本轮修改正式 SQLite Saver/Reader 的内部编码及新数据库页面布局；八 Stage、指标公式、Attempt/Turn 独立事实、请求时间戳与资格门槛不变。结果进程仍是 benchmark 诊断入口，正式 Coordinator 的线程拓扑尚未切换。**这些改动不等于整体 C1000 稳定容量目标完成。**

## 证据与实现

### 1. 固定指标字段不再重复编码名称

100 个请求的真实 Metrics 输出包含 300 条终态记录；其中 metrics JSON 约 434700 字节，measurements 约 191400 字节。保留所有值、使用固定字段位置后，metrics 为 227200 字节，减少约 47.7%。隔离编码两组交替耗时约 0.187 / 0.082 秒，包含输入校验与紧凑映射构造；这只是编码局部测量。

schema 17 的内部布局为：

```text
metric_name -> [unit, availability, unavailable_reason, source, statistics, formula_version]
```

所有位置都保存，null 不省略，统计名称和值不裁剪、不取整。编码只发生在 Saver 边界；省去每个 ScalarMetricRecord 的六字段字典适配和字段名字符串。其他任意 MeasurementRecord/dataclass 与动态 metadata 保持原编码规则。

ResultReader 的 turn_records、attempt_records、request_page 和 read_changes 恢复原有字段与冻结类型。未修改公式版本，measurement contract 仍为 `standard-window-v8`。schema 16 及更早文件立即拒绝；没有旧格式解码 fallback 或 migration。异常数组长度立即失败。

### 2. 编码更小不等于物理写入等比例减少

4 KiB 页面下，第一轮 120 秒紧凑格式结果中的 Attempt/Turn 表合计约 4.75 GB，payload 约 2.62 GB、unused 约 2.10 GB。实际记录大小处在“一页只能放一条”的区间，短测中仅缩小 JSON 并没有等比例减小数据库。

使用当前完整 schema、保留所有索引/trigger/事务，预编码 30000 个请求，以 `4,8,16,16,8,4 KiB` 顺序测量。每轮 checkpoint 都保持 32 MiB 字节阈值；编码和准备不计入 SQL 写入阶段，但单独记录。

8 KiB 页面两轮写入吞吐中位数约比 4 KiB 高 25%，数据库体积约小 20%；16 KiB 的慢轮被保留，没有稳定优势。因此候选新数据库固定使用 8 KiB 页面，正式默认自动 checkpoint 从 1000×4 KiB 调整为 500×8 KiB，保持原字节预算，不新增用户调参项。

页面尺寸在创建数据库和进入 WAL 前设置；不对已有文件做 VACUUM 或迁移。[SQLite 官方 page_size 文档](https://www.sqlite.org/pragma.html#pragma_page_size)说明其创建期设置边界。离线诊断仅对自己新建的空临时文件设置不同页面，没有改写用户结果文件。

### 3. 增加存储布局诊断并删除旧原型

`client_saturation --writer-diagnostics` 在 Run 结束后、请求测量窗口之外查询 dbstat，报告每个表/索引的 allocated/payload/unused bytes。查询在线程内执行；平台缺少 dbstat 时明确返回 unavailable。

`result_storage` 复用正式编码，并增加 prepared 身份与页面尺寸对照。删除旧的、不经 ResultReader 验收的 `--metric-layout` 原型，不保留两套正式编码或兼容路径。

## 验证口径

- 完整 HTTP 比较使用相同 C1000/4、20 events/s、5 秒预热、20 秒窗口；同一 512 条批次、32768 输入容量和输出双批上限，没有继续扩大队列。
- 基线 checkpoint 为 8192×4 KiB，候选为 4096×8 KiB；字节阈值相同。三对顺序为 AB、BA、AB。
- 纯 SQLite 页面对照只证明存储阶段能力，不能替代完整 HTTP 或 Run 资格。
- actual_pressure 与 HTTP 平均在途是不同投影，使用既有资格结果；不改公式让候选通过。
- 所有失败轮次保留。开启 writer diagnostics 的长测与无额外诊断的短测分别报告，不混成同一组中位数。

## 剩余限制

候选 C1000/4 三对短测为 2 通过 / 1 未通过，仍不稳定。关闭 Metrics/Saver 的三轮执行对照稳定在 4962–4981 req/s，HTTP 在途约 994–996，说明执行链自身有容量；完整结果处理的资源竞争仍然限制整体吞吐。

没有测量 GIL 等待分布，不能把全部竞争直接标成 GIL。系统只读检查未报告 thermal/performance warning，接入 AC 电源；这也不能证明不存在调度或频率变化。没有停止用户的其他应用或改变系统电源设置。

下一阶段需要进一步分解请求侧事实构造/交接与结果侧 Metrics 计算成本。当前 SQLite 单独写入已超过目标请求量级；本轮不支持通过增加 SQLite writer 或继续扩大队列解决剩余问题。

120 秒三轮、10 分钟、Observation 配对和正式结果进程切换仍未全部完成，不宣称整体容量验收通过。


## 逐轮结果

CPU/RSS 是测量窗口内同时采样的执行进程加结果进程，不含 Go fixture；RSS 是采样峰值。所有完整 HTTP 轮次均零请求错误、零 accuracy error，成功 Turn 数与最终提交数相等。资格 indeterminate 的轮次仍是未通过，不能作为成功轮次。

### 先导测量与长测

| 轮次 | req/s | actual_pressure | TTFT P99 ms | E2E P99 ms | CPU s | RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---|
| baseline20 | 4821.35 | 981.838 | 50.779 | 200.989 | 51.14 | 562.36 | pass |
| compact20 | 4734.15 | 979.327 | 50.815 | 201.067 | 50.09 | 534.66 | pass |
| compact120 | 4673.09 | 969.286 | 50.924 | 201.159 | 310.05 | 792.91 | pass |
| compact8k120-1 | 4322.38 | 958.288 | 51.690 | 202.384 | 297.44 | 733.91 | pass |

前两个是各一次 20 秒先导测量，compact20/compact120 使用紧凑指标但仍是 4 KiB 页面；compact120 和 compact8k120-1 均为 120 秒。不同版本的长测不合并算作同一个候选三次通过。

### C1000/4 三对交替

| 轮次 | req/s | actual_pressure | TTFT P99 ms | E2E P99 ms | CPU s | RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---|
| paired-1-baseline | 4874.05 | 985.786 | 50.749 | 200.851 | 52.16 | 599.84 | pass |
| paired-2-candidate | 4467.80 | 962.294 | 52.723 | 202.737 | 50.53 | 505.39 | pass |
| paired-3-candidate | 3649.35 | 943.353 | 52.935 | 206.496 | 45.81 | 421.31 | indeterminate |
| paired-4-baseline | 4000.65 | 944.246 | 52.321 | 202.918 | 50.76 | 553.59 | indeterminate |
| paired-5-baseline | 3873.65 | 945.185 | 52.051 | 202.680 | 49.71 | 506.75 | indeterminate |
| paired-6-candidate | 4394.95 | 963.543 | 55.398 | 205.838 | 50.15 | 516.25 | pass |

基线吞吐中位数 **4000.65**，候选 **4394.95 req/s**，提高 **9.86%**。E2E P99 中位数 **202.680 → 205.838 ms**，增加 **1.56%**，在 10% 限制内。候选三次中有一次 actual_pressure=943.4，不满足 950 门槛；没有继续十分钟测试来替代已失败的重复验收。

按各轮成功 Turn 数归一化后再取中位数，数据库 **9341 → 6332 bytes/Turn**，减少约 **32.2%**；整个 Run 的编码 CPU **52.10 → 38.48 μs/Turn**，减少约 **26.1%**。编码计时包括预热/收尾，与上表的测量窗口 CPU 不是同一时间范围。

### 控制组

| 轮次 | req/s | actual_pressure | TTFT P99 ms | E2E P99 ms | CPU s | RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---|
| control-c100-k4-1-baseline | 490.00 | 99.055 | 51.221 | 201.394 | 7.88 | 346.44 | pass |
| control-c100-k4-2-candidate | 486.25 | 98.313 | 52.284 | 202.573 | 7.85 | 289.67 | pass |
| control-c100-k4-3-candidate | 480.00 | 98.113 | 52.379 | 202.638 | 7.76 | 314.69 | pass |
| control-c100-k4-4-baseline | 485.00 | 98.070 | 52.350 | 202.611 | 7.86 | 359.36 | pass |
| control-c100-k4-5-baseline | 477.00 | 97.951 | 52.366 | 202.705 | 7.81 | 359.08 | pass |
| control-c100-k4-6-candidate | 487.10 | 98.289 | 52.308 | 202.539 | 7.99 | 353.02 | pass |
| control-c1000-k64-1-baseline | 300.00 | 995.333 | 50.787 | 3200.925 | 10.84 | 454.06 | pass |
| control-c1000-k64-2-candidate | 300.00 | 995.658 | 50.618 | 3201.446 | 10.85 | 401.27 | pass |
| control-c1000-k64-3-candidate | 300.00 | 995.454 | 51.577 | 3209.374 | 10.25 | 416.09 | pass |
| control-c1000-k64-4-baseline | 300.00 | 995.632 | 51.047 | 3204.478 | 12.02 | 481.73 | pass |
| control-c1000-k64-5-baseline | 300.00 | 995.584 | 50.633 | 3201.051 | 11.79 | 450.47 | pass |
| control-c1000-k64-6-candidate | 300.00 | 995.256 | 52.520 | 3206.545 | 10.46 | 438.28 | pass |

C100/4 吞吐中位数 **485.0 → 486.25**；C1000/64 为 **300.0 → 300.0 req/s**。两组均无超过 5% 的吞吐回退，12 轮全部通过既有资格。

### 预编码 SQLite 页面试验

| 轮次 | 页面 bytes | SQL 阶段 req/s | CPU s | 数据库 bytes | checkpoint s |
|---|---:|---:|---:|---:|---:|
| pages-1-4096 | 4096 | 19832.71 | 1.335 | 206864384 | 0.012 |
| pages-2-8192 | 8192 | 24465.85 | 1.030 | 165306368 | 0.016 |
| pages-3-16384 | 16384 | 21800.81 | 1.111 | 165412864 | 0.007 |
| pages-4-16384 | 16384 | 14513.87 | 1.230 | 165429248 | 0.014 |
| pages-5-8192 | 8192 | 26249.85 | 1.055 | 165322752 | 0.024 |
| pages-6-4096 | 4096 | 20627.86 | 1.310 | 206880768 | 0.012 |

数据准备与编码在 SQL 计时外，各阶段均有独立记录；包括 Session 启动和终态以及全部 Attempt/Turn。每轮最终计数均为 30000 Session/Attempt/Turn。此处是嵌入式存储隔离实验，不是 HTTP 容量。

### 执行隔离对照

| 轮次 | req/s | HTTP 平均在途 | E2E P99 ms |
|---|---:|---:|---:|
| 1 | 4967.25 | 994.786 | 200.320 |
| 2 | 4961.75 | 994.052 | 200.685 |
| 3 | 4980.60 | 995.965 | 200.317 |

此组显式关闭结果消费者，仅作诊断，不保留完整 Metrics/SQLite，不能声明正式 Run 资格。它支持继续定位结果处理竞争，不支持宣称完整路径已达到这些吞吐。

## 原始证据与复现

[完整记录归档](../benchmarks/reports/result-encoding-2026-09-29.json.gz)保存所有成功/失败轮次、原始命令、测试日志、环境和源码快照；reproduction_commands 是从有效参数重建的复现命令，原始批量执行命令另保留在 commands.jsonl。没有用最后源码冒充中间版本，缺失源码快照单独列出。

```bash
uv run python -m benchmarks.client_saturation --scenario full --result-owner process --identity-mode prepared --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --writer-batch-size 512 --writer-capacity 32768 --sqlite-checkpoint-pages 4096 --json
uv run python -m benchmarks.result_storage --requests 30000 --batch-size 512 --identity-order prepared --page-size 8192 --checkpoint-pages 4096
```

诊断结果进程开关不是产品配置。候选保存全部固定指标字段、使用更紧凑的 SQLite 格式，但没有改变结果队列/组批容量或测量公式。

## 工程验证与交付状态

- `uv lock --check`、Ruff 和 `git diff --check`：通过。
- 最终 `uv run pytest`：**1262 passed / 47 skipped**，260.87 秒，没有 Python warning。
- 首轮全量中的两项失败来自 E2E 测试直接解析旧 metrics_json 物理形状；改用 ResultReader 后保留原状态、指标可用性、取消后仅提交已准入工作等断言。两项独立复测和最终全量均通过，失败日志仍归档。
- 紧凑格式额外覆盖：Session/Attempt/Turn、请求分页、增量冻结记录、不可观测原因、空 formula_version、统计键顺序变化的幂等重交、错误布局拒绝、schema 16 立即拒绝。
- 核心 10054 行，相对提交 adc91ef2 增量 0；具体 SQLite Plugin 承担编码/解码与页面策略，没有迁移公共代码规避计数。
- 没有修改 Executor/Rust 生命周期；未执行不相关的 Cargo 或真实模型服务验收。47 个跳过项不算通过。
- 归档共含 **22 轮完整 HTTP、6 轮预编码存储、3 轮执行隔离**；含源码摘要的性能轮次均有对应精确源码快照，无缺失摘要。
- C1000/4 三轮全部通过、120 秒三轮、10 分钟、Observation 性能配对以及正式结果进程切换仍未完成。
