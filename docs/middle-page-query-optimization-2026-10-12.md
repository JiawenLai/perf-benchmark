# 百万级中间页：保持精确语义的索引分页优化

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

日期：2026-10-12。基线为上轮已优化的查询实现，HEAD `9bcdfa39` 加既有未提交改动。SQLite schema 19 / `standard-window-v8` 不变；未 commit。

## 完整调用结果

继续使用 `/tmp/perf-query-optimization-20261012` 的原冻结数据，未重新生成、重封存或增加索引。两版各两个独立进程，每块三轮；下表对六个完整 Reader 调用样本直接取中位数，包含实际 total、资格证明、取键、租约/源校验和最终字段解码。

| 百万组操作 | 本轮优化前 ms | 本轮优化后 ms | 倍数 |
|---|---:|---:|---:|
| 首页，50 条 | 17.300 | 16.528 | 1.05 |
| 中间页，offset=500000，50 条 | 583.220 | 184.395 | 3.16 |
| 末页，offset=999950，50 条 | 16.609 | 15.951 | 1.04 |
| Run overall 正式指标，控制项 | 4.895 | 4.777 | 1.02 |
| 跨三 Run 正式指标，控制项 | 51.779 | 50.697 | 1.02 |

中间页约减少 **68.4%** 延迟。返回排序、offset、limit、精确 total、事实和指标不变。未修改的分支存在小幅时间波动：六样本中位数最明显的反向波动约为十万 varied 的 Attempt 采样查询慢 4.6%；不宣称所有查询均加速。

**整体复杂度仍为 O(N)**：每次调用都重新证明数据形状，证明需要扫描窄索引；Session 索引的 offset 也需跳过前缀。本轮减少的是宽行关联和逐 Session 排序的常数成本，没有用估算、缓存或改 API 把它描述成常数时间随机访问。

## 根因与查询改动

上轮已将唯一 Trial 的排序限制到 Session 内，中间页仍须逐个经过前 50 万个 Session/Turn，执行关联和分块排序后丢弃。最终诊断块中，旧完整调用约 599ms，新完整调用约 189ms。

新实现只在确有足够跳过工作的无筛选 Turn 页上，先做实际基数证明，然后将 LIMIT/OFFSET 下推到 Session 索引上的子查询：

```sql
SELECT q.id
FROM (
    SELECT id, ordinal
    FROM sessions
    WHERE trial_id = ?
    ORDER BY ordinal
    LIMIT ? OFFSET ?
) s
JOIN turn_keys k ON k.session_key = s.id
JOIN turns q ON q.id = k.id
ORDER BY s.ordinal, q.ordinal, k.turn_id;
```

靠近尾部时沿用原反向页策略，将父查询和全部外层排序键反向，取出后恢复顺序。精确 total、证明、取键和解码处于同一个 `BEGIN` 读事务，不会在两个提交版本之间混用数量和位置。

新计划为 `CO-ROUTINE s`，父 offset 只遍历 `sessions_trial_order` 覆盖索引，子查询最多输出 page_size 个 Session；后续 turn_keys/turns 关联仅处理目标页。外层仍保留完整旧排序键，实际排序限于目标页。

单纯追加 `s.id IN (分页子查询)` 的实验候选仍让优化器扫描外层 Session 索引并过滤，未采用。最终方案使用 SQLite 已有的 FROM 子查询与延后计算模式；参考 [SQLite 子查询与协程优化](https://www.sqlite.org/optoverview.html#subquery_co_routines) 和 [EXPLAIN QUERY PLAN](https://www.sqlite.org/eqp.html)。源码没有遗留该候选查询。

## 为什么可以把请求 offset 用在 Session 上

仅当以下条件在同一读事务内得到证明时应用该查询：

- 只有指定 Run；当前页只涉及一个 Trial。
- 查询为 Turn，无 status、时间、采样、Turn ID 或 Session ID 筛选。
- 选定方向的 skip 不小于 `max(total // 4, 4 * page_size)`，避免小页/边缘页付出全量资格扫描成本。
- 实际 Session 表行数等于当前请求的精确 total。不满足时立即停止后续证明，避免多 Turn 数据的额外键扫描。
- 全表 turn_keys 行数、不同 session_key 的数量，以及该 Trial 内不同 Session ordinal 的数量，均等于该 total。

证明依据是实际关系表及既有主键/外键不变量，完全不读取 `Session.turn_count`、Run/Trial 的计划数量或“平均每个 Session 有几个 Turn”：

1. 每个实际 Turn 的主键必在 turn_keys 中；实际 Turn 数等于 turn_keys 数，因此不存在尚无实际 Turn 的多余键。
2. 键总数等于不同 session_key 的数量，每个 Session 最多一个键；再结合 Session 总数与实际 Turn 总数相等，得出每个 Session 恰有一个实际 Turn。
3. 指定 Trial 内不同 ordinal 的数量等于全部 Session 数，得出这些 Session 均属于该 Trial 且 ordinal 唯一。无需 ordinal 连续、从零开始，或与物理 ID 相同。
4. 因而父 Session 的排名与实际 Turn 的排名一一对应；原排序的次级 Turn 键不会在不同 Session 之间改变次序。

多 Turn、Attempt/重试、不同 Session 有相同 ordinal、缺失实际 Turn、身份/状态/时间/采样筛选等仍使用其原有精确查询策略。没有异常后切换后端、旧 schema 兼容、migration、持久排名缓存或新增配置；没有假定冻结数据天然满足条件。

## 分段证据与剩余成本

百万组新实现的同一次诊断调用中，SQLite `execute()` 部分约为：

| 阶段 | execute ms | 计划 |
|---|---:|---|
| 实际 Turn total | 1.89 | turns_revision 覆盖索引 |
| 实际 Session 数量 | 2.47 | sessions_revision 覆盖索引 |
| 键/Session/ordinal 基数证明 | 148.54 | turn_keys_session 与 sessions_trial_order 覆盖索引 |
| 父 offset 与目标 Turn 取键 | 21.05 | CO-ROUTINE，随后按页做键和 Turn 主键查找 |

这些是一个独立诊断块的 execute 时间，不含后续 cursor fetch，且 EXPLAIN 探针不计入 execute；不能当作各阶段的独立中位数，也不拼接成上表正式收益。

证明现在占主要成本。若要消除这部分线性工作，需要由写入/封存结构长期保证查询所需的唯一性或排名信息；当前冻结结构没有这些约束。本轮依靠每次实际证明保留现有结果格式与读取语义，接受其可测量的剩余成本。

## 边界、不同页大小与筛选

独立边界矩阵每版三轮，完整调用中位数，单位 ms；14 类查询的完整返回值逐值 hash 均一致。

| 查询 | 前 | 后 |
|---|---:|---:|
| offset=249999，未到资格阈值 | 303.16 | 303.64 |
| offset=250000，到资格阈值 | 303.16 | 179.46 |
| offset=400000 | 476.19 | 185.35 |
| offset=500000 | 590.05 | 189.02 |
| offset=666000，正向 | 781.59 | 195.21 |
| offset=666667，反向 | 635.51 | 179.88 |
| offset=700000 | 582.41 | 178.19 |
| offset=749950，反向资格边界 | 479.89 | 176.97 |
| offset=750000，反向 skip 低于资格阈值 | 491.93 | 474.43 |
| 中间页 limit=1 | 594.75 | 187.83 |
| 中间页 limit=1000 | 623.06 | 222.92 |
| 中间页指定 Trial | 1202.71 | 807.88 |
| 中间页 status=succeeded，不应用本轮策略 | 730.96 | 726.26 |
| Attempt 中间页，不应用本轮策略 | 751.81 | 744.83 |

资格阈值是避免证明成本抵消收益的内部查询选择，不是放宽测量/HTTP 门槛；阈值两侧均保持完全相同的分页语义。

## 一致性、验证与复现

- 现有 65 类完整读取结果，加独立 14 类边界/页大小/筛选矩阵，均与本轮旧实现 hash 一致；0 差异。
- 原 72 个 SQLite/Parquet 文件的 SHA-256 在每块测量前后完全一致，包含百万组源文件和完整归档；没有修改源 identity/revision。
- 原实现包快照保留于 `/tmp/perf-middle-reader-before-20261012`，两版各两个独立进程的源指纹一致。基线为上轮最终实现，不与最初约 1.7 秒的未优化路径计算本轮倍率。
- 最终实现两块各三轮、每轮 20 个并发 HTTP 请求，共 120 次，固定 4 秒门槛全部通过，最慢 **286.238ms**。4 个读者槽位和 32 个等待上限保持。
- 性能测量先完成，再跑测试；未清空 OS 文件缓存，不称为磁盘冷读。这是冻结结果读取性能，不是模型服务容量或运行中发压干扰结论。
- 中间页的固定 SQLite VM 预算回归在旧实现失败，在新实现通过；原首页/末页的既有预算没有放宽。
- 新增 ordinal 稀疏/重复、总数相等但 Session 内实际键分布不均、Attempt-only 键/缺失 Turn、计划数量与实际数量不一致等测试。45 项相关测试通过，无 warning。

最终 `uv run pytest`：**1321 passed、47 skipped，275.61 秒，无 pytest warning**。`uv lock --check`、全部变更 Python 文件的 Ruff、`git diff --check` 通过。核心仍为 10,144 行，相对 HEAD +14 来自此前改动，低于 10,200 硬门槛；本轮没有新增核心行。47 项跳过涉及显式启用的真实服务/数据集、监控栈及性能验收，不算本轮通过。全量测试后再次核验 72 个冻结文件及最终生产实现指纹一致。

普通完整路径复测：

```bash
uv run python -m benchmarks.query_reader_optimization \
  --root /tmp/perf-query-optimization-20261012 \
  --output /tmp/middle-reader-retest.json.gz \
  --reference benchmarks/reports/middle-page-before-2026-10-12.json.gz
```

额外的边界/页大小/筛选矩阵复测：

```bash
uv run python -m benchmarks.middle_page_optimization \
  --root /tmp/perf-query-optimization-20261012 \
  --output /tmp/middle-matrix-retest.json.gz \
  --reference benchmarks/reports/middle-page-matrix-before-2026-10-12.json.gz
uv lock --check
uv run pytest
```

保留原冻结数据和旧包快照以便复测；实验快照不随生产发行。未 commit。

- [普通复测脚本](../benchmarks/query_reader_optimization.py)、[中间页矩阵与 SQL 诊断](../benchmarks/middle_page_optimization.py)
- [六样本对照、边界矩阵与冻结指纹](../benchmarks/reports/middle-page-comparison-2026-10-12.json.gz)
- [本轮旧实现第一块](../benchmarks/reports/middle-page-before-2026-10-12.json.gz)、[旧实现重复块](../benchmarks/reports/middle-page-before-repeat-2026-10-12.json.gz)
- [最终实现第一块](../benchmarks/reports/middle-page-after-2026-10-12.json.gz)、[最终实现重复块](../benchmarks/reports/middle-page-after-repeat-2026-10-12.json.gz)
- [矩阵旧实现](../benchmarks/reports/middle-page-matrix-before-2026-10-12.json.gz)、[矩阵最终实现](../benchmarks/reports/middle-page-matrix-after-2026-10-12.json.gz)
- [初始 SQL 探针](../benchmarks/reports/middle-page-sql-probe-2026-10-12.json.gz)、[父子查询探针](../benchmarks/reports/middle-page-parent-sql-probe-2026-10-12.json.gz)、[第一个候选完整复测](../benchmarks/reports/middle-page-first-candidate-2026-10-12.json.gz)
