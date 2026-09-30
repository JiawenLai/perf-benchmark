# 长时间压测的结果存储重构建议

## 状态与证据边界

2026-09-29，生产基线 `bddb53f4`，SQLite schema 17。本轮为源码调研、架构建议和离线无损编码试验；没有修改生产存储、保留策略、公式、精度或队列容量。

上游证据见 [开源工具结果存储调研](upstream-result-storage-2026-09-29.md)。既有完整 HTTP 证据见 [上一轮报告](result-encoding-2026-09-29.md)。

## 1. 先确定规模，而非继续只改页面参数

现有短输出 fixture 的数据库中位数约 6332 bytes/成功 Turn，包括 Session、Attempt、Turn 和相关索引/通知。以下按 5000 成功请求/秒、每请求一个 Turn、没有重试、固定这一负载外推，采用十进制 GB/TB；不是实测一周结果，也不包括 WAL、Metrics 临时目录或报告。

| 平均每请求占用 | 10 分钟：300 万请求 | 一周：30.24 亿请求 |
|---|---:|---:|
| 6332 B，当前 fixture | 19.0 GB | 19.15 TB |
| 1000 B | 3.0 GB | 3.024 TB |
| 500 B | 1.5 GB | 1.512 TB |
| 100 B | 0.3 GB | 302.4 GB |

固定每请求平均大小只降低增长系数；全量保留仍随请求数增长。可压缩的重复数据比例取决于真实负载，不能把确定性 fixture 的比例当成所有工作负载保证。要求长期固定空间，需要明确改变明细保留契约。

## 2. 已测体积分解

上一轮 `compact8k120-1`：542218 个成功 Turn，文件 3432751104 bytes。

| 内容 | allocated bytes | 占比约 |
|---|---:|---:|
| attempts | 1482481664 | 43.2% |
| turns | 1482481664 | 43.2% |
| sessions | 268550144 | 7.8% |
| result_changes | 90865664 | 2.6% |
| 全部索引，包括 result_changes_key | 107847680 | 3.1% |

所有页面 unused 合计 535841302 bytes，约 15.6%，已包含在以上分配中，不可再加一次。主要来源是两个宽事实表及其重复表示；不是索引占据大多数空间。

重新运行 `benchmarks.result_storage.prepare` 后，无重试样本的 Turn measurements/metrics 为 997/1174 bytes，Attempt 为 780/949 bytes。四块 JSON 合计 3900 bytes。固定字段名、指标定义、请求画像、空统计字段，以及 Turn 与最终 Attempt 中相同的数据都重复保存。

## 3. 推荐物理模型：一个 SQLite，按访问方式存储

目标是保持领域事实与公开 Reader 能力，取消“每个领域 snapshot 都直接成为宽 JSON 行”的物理布局。下表为候选模型，尚未完成正式 schema；不同时引入多个正式存储后端。

| 数据 | 候选物理表示 | 原因 |
|---|---|---|
| Run/Trial、条件证据、版本、汇总和资格 | 小型关系表 | 保持直接读取和比较 |
| 指标定义、低基数画像/配置 | 内容精确关联的字典表 | 单位、来源、公式等无需每请求重复；不能只按指标名假设定义一致 |
| Session/Turn/Attempt 身份与常用筛选字段 | 窄表、数据库内部整数键、必要的复合索引 | 覆盖 Trial、状态、usage 范围、缓存、时间、分页和 Attempt 关联 |
| 不可变明细、时间戳序列、扩展指标、动态 metadata | 按有界批次编码的压缩事实块，BLOB 存在同一个 SQLite | 跨记录利用重复，保留独立可解码边界；不增加用户可见旁路文件 |
| 提交进度与增量读取 | 提交批次描述及必要的实体变更位置 | 减少逐条重复 JSON 主键；保留单调顺序、游标身份和完整可重读语义 |

原始公共 ID 如果不能从明确规则精确还原，仍需保存；不能把 UUID 换整数后悄悄改变外部关联。固定字段采用类型化整数/浮点/nullable 列，保留纳秒精度。插件的动态字段保留显式扩展载体，不为每个 metric-value 建一条 EAV 行而扩大行数和索引。

块格式优先评估已有 PyArrow IPC + ZSTD；这是候选而非已选定正式实现。必须比较类型化窄行和压缩块在空间、编码 CPU、分页读放大上的成本，选择满足要求的最简单布局。

### 原子性、读取和生命周期

- 同一事务写入字典、事实块、检索条目、变更描述；提交后才推进提交水位。不得只确认压缩完成或缓存接收。
- 首轮按现有最多 100 条、100 ms 与 8192 记录容量组块；按 kind 分组后块可能很小。最后不足批次在 flush 时提交。编码中、在途记录都计入原容量，不增设隐形积压。
- 单页查询先用窄索引定位，再有界解码所需块；限制解压后大小与缓存占用。不能每翻一页扫描或解压整个 Run。
- 常用过滤字段必须在查询投影中；当前 `json_extract` 条件逐项替换。不能把所有字段藏进 BLOB 后声称原查询能力无损。
- 同身份重交仍做完整内容一致性验证；冲突失败。内容校验不能仅用有碰撞可能的 hash 代替精确比较。
- Turn 和 Attempt 的事实仍独立。可共享已验证完全相同的不可变子内容，不能假设最后 Attempt 就等于整个 Turn。
- Reader 只恢复已存值；指标公式仍由 Metrics 独占。不能删除派生值后把计算悄悄转移到 Reader。
- Session 从启动到终态的更新、乱序父子、取消部分结果、崩溃恢复、终态冲突均需覆盖。
- 不按 Observer 已读就删除变更记录：离线新 Reader 与旧游标仍可能需要它们。批次游标重构须同步明确版本和顺序。
- schema 升级，旧格式立即拒绝；不建立兼容后端或 migration。

## 4. 离线试验：重复数据可压缩，但尚非存储验收

现有 Metrics 生成 3000 个请求、12000 条记录（包含 Session 启动和终态）。调用正式 `_database_row` / `_encode_row`，按 kind 做 Arrow IPC 编码，对每个块解码并逐值验证完全相等，没有删除任何字段。

| 每 kind 块记录数 | 未压缩 IPC bytes/请求 | ZSTD IPC bytes/请求 |
|---|---:|---:|
| 32 | 5183.22 | 432.57 |
| 100 | 5064.26 | 212.24 |
| 512 | 5018.99 | 130.77 |

以上只计算编码载荷，**不包含 SQLite 页面、窄索引、变更表、事务、生产查询**。512 是离线编码对照，不是允许修改正式组批上限。当前正式 100 条混合批次拆成每种记录后更接近小块情形。

fixture 的配置、指标值和时间规律高度重复，结果不代表高基数 metadata、不同错误信息、长输出、不规则时间戳的压缩率。压缩也不是免费：本次 32 条块完整构造/编码/解码验证 CPU 约 0.225 s，未压缩约 0.033 s；100 条块约 0.078/0.018 s。只做了一轮，不作为吞吐结论。

复现（在基线源码和已有 uv 环境中执行）：

```python
from collections import defaultdict
from benchmarks.result_storage import prepare
from perf_benchmark.plugins.saver.sqlite import _database_row, _encode_row
import pyarrow as pa
import pyarrow.ipc as ipc

groups = defaultdict(list)
for record in prepare(3000, "prepared"):
    kind, row = _database_row("run", record)
    groups[kind].append(_encode_row(row, kind))
for batch in (32, 100, 512):
    for codec in (None, "zstd"):
        size = 0
        for rows in groups.values():
            for offset in range(0, len(rows), batch):
                subset = rows[offset:offset + batch]
                table = pa.table({str(i): pa.array(col)
                                  for i, col in enumerate(zip(*subset))})
                sink = pa.BufferOutputStream()
                with ipc.new_stream(sink, table.schema,
                        options=ipc.IpcWriteOptions(compression=codec)) as writer:
                    writer.write_table(table)
                buf = sink.getvalue()
                size += buf.size
                restored = ipc.open_stream(buf).read_all()
                assert list(zip(*(restored.column(i).to_pylist()
                                  for i in range(restored.num_columns)))) == subset
        print(batch, codec, size, size / 3000)
```

Arrow 官方支持 IPC 流式批次及 LZ4/ZSTD 压缩：[IPC](https://arrow.apache.org/docs/python/ipc.html)、[IpcWriteOptions](https://arrow.apache.org/docs/python/generated/pyarrow.ipc.IpcWriteOptions.html)。

## 5. 一周测试还需要明确保留策略

当前默认继续保留全部事实，先做无损物理重构；用户尚未批准删减明细或近似统计。

如果目标是明确的长期磁盘预算，应另行批准长测保留契约：

- 全量请求仍参与计数、成功失败率、压力资格和选定时间窗统计；明细未保留不等于请求未计入。
- 近期明细窗口与历史样本各有明确上限；失败、取消、慢请求样本也必须有上限，故障风暴下“所有失败永存”不是有界方案。
- 保留策略、采样算法、覆盖时段、总数/保留数/淘汰数写入 SQLite；Reader/TUI 明确显示无法下钻，不把采样数据当全量。
- 高基数分组与任意标签同样需要约束；按 endpoint 聚合时不能使用每次不同的 request ID 作为 endpoint。
- 当前精确 `quantile_disc` 不得静默改成 histogram/sketch。精确全局分位数仍需精确分布状态或外部排序，其成本随数据多样性增加；各分钟 P99 不能平均成全局 P99。若要采用有界近似分布，必须明确误差、版本和比较资格的改变。
- 固定空间方案还要验证 SQLite 复用页面和 WAL 大小，不能只 DELETE 后按逻辑行数计算磁盘预算；不要靠频繁全库 VACUUM 解决持续写入。

如果要求“任意历史请求永久下钻、原始纳秒事实完整、全局精确分位数、一周仅几 GB”，对一般负载不能保证同时满足。压缩不会消除原始信息的增长。

## 6. 不能漏掉的另外两个增长点

1. `plugins/metrics/standard/backend.py` 保存 turns、attempts、itl、sessions、occupancy 临时表，`release_trial` 才删除。`storage.py` 的默认 512MB memory_limit 允许落入临时目录，但不限制临时磁盘总量。一个一周 Trial 的临时事实和精确 ITL 统计也要做容量预算。不能擅自把一个 Trial 切成短 Trial 而改变窗口/重复语义。
2. `docs/request-analysis.md` 明确 HTML 嵌入全量请求、浏览器保存全部数据。即使 SQLite 缩小，导出后重新展开 JSON 仍会形成巨大 HTML。长期报告需改为汇总报告与 ResultReader 按需分页下钻，并明确离线完整自包含明细报告的规模边界。

峰值磁盘验收应统计 SQLite + WAL + Metrics spill + 导出产物，并单列崩溃/收尾时的临时空间。

## 7. 执行顺序与决策门槛

1. 保留当前 schema17 对照，补高基数 metadata、不同指标可用性、重试、多 Turn、64 chunks 与时间抖动样本。
2. 做 SQLite 内压缩事实块 + 常用筛选窄索引的最小端到端原型，覆盖提交、Reader 分页与增量读取；测出包括索引/WAL在内的 bytes/Turn。
3. 比较无损新布局与当前布局的 CPU、RSS、查询 P99、写入容量、完整 flush；以至少 5 倍体积缩减作为本短输出 fixture 的探索目标，未实测不得宣称达到。高熵负载不承诺相同比例。
4. 保留正式测量语义，执行既有 C1000/4、控制组及取消/故障验收；空间换来的 CPU 回退必须计入结果，不能只测压缩文件。
5. 同步解决 Metrics 临时状态和全量 HTML 的增长点；给出完整长期峰值容量模型。
6. 若需要固定长期预算，再确认并实现新的明细保留与统计精度契约。不能用这种语义变化代替前五步的无损优化。

本轮未执行生产改动，因此没有重新执行全量 pytest；离线编码试验逐值回读断言通过。没有 commit/push。
