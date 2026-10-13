# 正式汇总与百万级请求分页优化

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

日期：2026-10-12。基线 HEAD `9bcdfa39` 加既有未提交分层存储实现；SQLite schema 19、`standard-window-v8` 未变。未 commit。

## 实测结果

所有优化前后测量共用本轮生成一次并保留的冻结数据，未重新生成、重封存或增删索引。两版各两个独立进程测量块，每块三轮；下表对六个完整调用样本直接取中位数，单位 ms。

| 百万组操作 | 优化前 | 优化后 | 加速倍数 |
|---|---:|---:|---:|
| 请求首页，50 条，含精确 total | 1612.304 | 17.525 | 92.00 |
| 中间页，offset=500000 | 1736.594 | 609.180 | 2.85 |
| 末页，offset=999950 | 1871.286 | 16.819 | 111.26 |
| Run overall 正式指标 | 13.812 | 5.103 | 2.71 |
| Trial overall 正式指标 | 13.538 | 5.985 | 2.26 |
| Run 记录 | 13.084 | 4.458 | 2.94 |
| 已保存汇总计数 | 12.607 | 4.202 | 3.00 |
| 分组指标 | 13.525 | 5.948 | 2.27 |
| 正式曲线 | 26.260 | 12.117 | 2.17 |
| 完整正式汇总记录流 | 46.543 | 40.753 | 1.14 |
| 跨三 Run 正式指标点与定义 | 60.502 | 52.762 | 1.15 |

页数、返回字段、排序、筛选、精确 total 与指标没有删减。中间页仍要遍历约半数请求，改善后仍约 609ms；这不是常数时间分页。唯一 Trial 时能按 Session 索引分块排序；跨多个 Trial 的全局排序保持原语义，百万级数字不外推到任意多 Trial 布局。

单 Turn 点读保留源验证和租约，头/中/尾的中位数分别为 13.007、12.677、12.680ms，没有将点读改为 Parquet。小型边界组末页中位数约增加 0.8%，不据此宣称所有操作均加速。

中间页后续在同一冻结数据上从 583.220ms 降至 184.395ms，使用实际基数证明与父索引先分页；仍有线性证明成本。见[中间页续篇](middle-page-query-optimization-2026-10-12.md)。本报告保留上轮历史数字。

## 瓶颈与改动

### 正式汇总

原 `SummaryReader._rows()` 每次创建 DuckDB 连接，注册全部 12 张永久表；每表再创建一层 `_stored_*` 中间视图。仅注册全部视图的独立计时约 11–12ms，而百万组 Run overall 完整调用约 13–14ms，准备成本占主导。

现在固定 Reader SQL 只注册实际引用的表及其定义依赖，且每表直接创建一个视图。连接仍由调用独占并关闭；没有共享跨线程连接、常驻全量数据缓存或新增生命周期接口。完整正式记录流需要全部永久表，仍注册全部表。Reader 构造时的完整永久 hash/schema/身份校验保持。

跨 Run `analyze()` 也省去每表的中间视图，直接在各 Run 的独立 schema 注册 Parquet，再恢复 `main` 创建公共分析视图。定义 ID 始终在本 Run 内连接，不将局部字典 ID 当全局键，也未为任意用户 SQL 实现自制解析器。

### 请求分页

原 `count(*)` 每次遍历请求 → turn_keys → sessions → trials，原取页查询还按 `t.ordinal,s.ordinal,q.ordinal,k.turn_id` 全局排序。百万组剖析约 1.7s 花在 SQLite 执行，封存校验、重复租约及结构验证合计只有十余 ms，不能解释秒级瓶颈。

保持同一个 SQLite 读事务的 count、取键和解码：

1. 事务快照证明仅有指定 Run，且没有 Trial/Session/Turn 身份筛选时，直接精确计数实际请求表；状态、时间、采样筛选照常应用，必要的 request_facts 关联保留。没有使用尚未收尾的 Run/Trial 计数，也没有 approximate total。
2. 该页仅涉及一个 Trial 时，显式约束 `s.trial_id`，移除恒定的 Trial ordinal 排序键。SQLite 使用既有 `sessions_trial_order` 索引，只在 Session 内排序。原计划为 `USE TEMP B-TREE FOR LAST 3 TERMS OF ORDER BY`，新计划为 `LAST 2 TERMS`。新增条件等价于事务中已确认的 Trial 身份；多个 Trial 时不删除影响全局顺序的键。
3. 靠近尾部的页使用精确 total 计算反向 offset，将所有排序键反向后取页，再恢复原顺序。只有反向跳过量不到正向的一半才切换，避免中间页反向遍历的额外成本。最后不足一页时按实际页长度计算，不漏行或重复行。
4. offset 已越过精确 total 时跳过无结果的取键查询。正文/画像/指标仍只解码最终选出的那一页。

这些是查询执行改动，没有 schema、索引、writer、封存布局、指标公式或协议契约改动；没有兼容路径、migration、失败后更换读取后端或新增配置。

依据是 SQLite 的索引/分块排序和 DuckDB 的原生关系视图能力。参考 [SQLite 查询优化](https://www.sqlite.org/optoverview.html)、[EXPLAIN QUERY PLAN](https://www.sqlite.org/eqp.html)；最终取舍由当前锁定库版本上的实测与行为测试验证。

## 同源、重复性与边界

- Apple M4 / 10 核 / 16 GiB RAM，CPython 3.12.9；本轮复用此前正式 fixture，经 Standard Metrics 和 SQLite Saver 生成十万 varied、64 Turn / 72 Attempt 边界、百万 standard 三组。
- 上轮临时数据已清理，本轮先生成一次，再保留于 `/tmp/perf-query-optimization-20261012`。**本轮 before 与 after 是同一份文件**；不使用上轮测量值计算本轮收益。
- 72 个 SQLite/Parquet 文件的逐文件 SHA-256 在每次完整测量前后保持一致；三个 Run 的身份、revision、归档和所有源事实均未改写。
- 未提交旧实现的 Python 包快照保留于 `/tmp/perf-query-reader-before-20261012`，用于原实现的独立进程重复测量；旧/新各自两块的生产文件内容指纹一致。
- 测量顺序：原实现 → 第一个候选 → 原实现重复 → 最终实现 → 最终实现重复。候选用于验证单项改动，最终表仅合并两个原实现块与两个最终实现块。各阶段串行，性能测量不与 pytest 同时执行；未清空 OS 文件缓存。
- **65 类被测返回结果逐值 hash 一致，0 差异**：含三组头/中/末页、头/中/尾 Turn ID、Turn/Attempt 状态/时间/采样筛选、边界组完整 Turn 记录、全部正式汇总记录流及跨 Run 正式结果。Hash 复用既有类型化编码，保留 int64、float64 bit、null/缺字段语义。
- 首个原实现 HTTP 重复尝试曾发生一次请求首页 TimeoutError；该次在写性能报告前中止，未保留其逐查询耗时，只保留捕获到的失败事件。它不参与六样本中位数，也没有被算作门槛通过。随后独立原实现重复块完整保存并通过；失败记录单独链接。
- 两个最终实现块各三轮、每轮 20 个并发 HTTP 接口，共 120 次请求，固定 **4 秒**超时门槛全部通过；最慢请求 **405.791ms**。ResultsService 的 4 个读者槽位和 32 个等待上限保持。
- 此结果是冻结结果库的离线查询性能，不是正在发压时的客户端干扰、真实模型容量或完整 Observation 验收。

另有直接重放捕获 SQL 的独立诊断块：旧关联计数与全局取键、新计数与分块取键的结果一致。它与完整 Reader 测量处于不同进程/时刻，未控制 OS 缓存状态；其时间不能加回上表或计算正式端到端收益。保留完整 SQL、计划和分段样本供审计。

## 验证与复现

新增真实 SQLite 查询工作量回归：2048 Session 的首页、尾部完整/不完整页，在取键 SQL 的固定 VM 指令预算内完成。旧实现首页触发 `sqlite3.OperationalError: interrupted`，新实现通过；这是防止 LIMIT 前全量排序/遍历的检查，不限制精确 total 的必要工作，也不使用脆弱的墙钟断言。

新增单/多 Trial、父 ordinal 相同的 Turn/Attempt 顺序与精确 total、指定/缺失 Trial、越界页等测试；已有运行中部分结果、时间重叠、采样、最终 Attempt、永久损坏、源 revision 漂移、租约与七天清理测试继续通过。最终相关测试 **38 passed**，无 warning。

最终 `uv run pytest`：**1314 passed、47 skipped，282.76 秒，无 pytest warning**。`uv lock --check`、全部变更 Python 文件 Ruff 和 `git diff --check` 通过。核心仍为 10,144 行（相对 HEAD +14，来自此前改动），低于 10,200 硬门槛；本次查询优化没有新增核心行。47 项跳过涉及需显式启用的真实服务/数据集、监控栈和性能门槛，不计为本轮验收通过。全量测试后再次核验 72 个冻结文件和最终生产代码指纹一致。

首次生成冻结数据（目标目录必须不存在）：

```bash
uv run python -m benchmarks.query_reader_optimization --root /tmp/perf-query-optimization-20261012 --build
```

对已保留的冻结数据测量与逐值对照：

```bash
uv run python -m benchmarks.query_reader_optimization \
  --root /tmp/perf-query-optimization-20261012 \
  --output /tmp/query-reader-retest.json.gz \
  --reference benchmarks/reports/query-reader-before-2026-10-12.json.gz
uv lock --check
uv run pytest
```

脚本会在文件身份、返回结果或固定 HTTP 门槛失败时非零退出；HTTP 失败先保存证据。不删除冻结数据，不会向结果库增加索引或写入正式事实。原实现重复使用当前任务保留的旧包快照，将其置于 Python import path 首位；该快照是实验基线，不随生产发行，也不是兼容层。

- [测量脚本](../benchmarks/query_reader_optimization.py)
- [六样本对照与冻结文件指纹](../benchmarks/reports/query-reader-comparison-2026-10-12.json.gz)
- [原实现第一块](../benchmarks/reports/query-reader-before-2026-10-12.json.gz)、[原实现重复块](../benchmarks/reports/query-reader-before-repeat-2026-10-12.json.gz)
- [最终实现第一块](../benchmarks/reports/query-reader-after-2026-10-12.json.gz)、[最终实现重复块](../benchmarks/reports/query-reader-after-repeat-2026-10-12.json.gz)
- [原实现曾发生的 HTTP 超时事件](../benchmarks/reports/query-reader-baseline-timeout-2026-10-12.json.gz)
- [SQL 分段诊断](../benchmarks/reports/query-reader-sql-components-2026-10-12.json.gz)
- [去除全局排序的候选](../benchmarks/reports/query-reader-first-candidate-2026-10-12.json.gz)、[反向分页的候选](../benchmarks/reports/query-reader-reverse-candidate-2026-10-12.json.gz)
