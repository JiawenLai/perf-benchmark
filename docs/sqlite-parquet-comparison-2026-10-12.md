# SQLite 与 Parquet 正式数据对照实验

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

日期：2026-10-12。代码基线：`9bcdfa39`，SQLite schema 19 / `standard-window-v8`。
**仅新增实验脚本、原始记录和本报告；生产代码、配置、公式、SQLite 权威路径均未修改。**

## 结论

- 本次候选 Parquet 归档保留全部已提交表内容，标准与 varied 十万组、百万组减少约 85.70%–89.02% 体积。
- 四组全部 20 张表，共 6,009,499 行逐列类型/值校验一致；80 项整表核对、公开请求事实/指标解码和跨 Run 查询结果均 0 差异。三次封存的逐文件 SHA-256、大小、行数与 schema 完全相同。
- Parquet 适合此次归档布局和跨 Run 明细扫描。按 ID 下钻、首页和深分页均较 SQLite 慢；正式汇总查询加入连接准备成本后也较慢。
- 保留 SQLite 实时提交与索引查询有测量依据；此实验不支持把所有读取统一切到 Parquet，也未实施任何格式切换。

## 实验设计与边界

设备为 Apple M4，10 核、16 GiB RAM、macOS 26.6.2 / APFS；Python 3.12.9、SQLite 3.47.1、DuckDB 1.5.5、PyArrow 25.0.1。
版本、锁文件与实验脚本 SHA-256 保存于原始记录。没有改压缩参数挑选最好的结果。

1. 复用 `benchmarks.result_storage.prepared_batches` 与实际 Standard Metrics、SQLite Saver，生成 body-free 不可变正式结果。每 Run 的公共身份独立，提交一次后不再变更。
2. 标准组全部成功；varied 组增加唯一 SHA-256 metadata、16 个模型分组和变化的 usage。边界组 64 Turn / 72 Attempt，包含失败、取消、重试、非流式、非文本、usage 缺失、Unicode、嵌套 null 与负零。
3. 边界变化先进入 Metrics；typed scheduling 的重试 Attempt 数在 finalize 之前修正。实验局部 fixture 替换在生成后恢复，不修改生产源码。
4. Parquet **原样镜像所有用户表**，包括字段存在 mask、字典、紧凑指标 JSON、Run/Trial、窗口/分组、行修订、结果身份。保留 int64 纳秒、float64、null、UTF-8 与 BLOB；不删字段、不另算指标、不预建索引或汇总。
5. SQLite 文件包含当前索引、schema 与 trigger；Parquet 没有 SQLite 的二级索引/约束。这是比较的物理布局差别，不能称为格式支持完整生产契约。
6. 每表一个 Parquet 文件，ZSTD level 3、dictionary/statistics 开启、row group 65536 行。保留当前紧凑 JSON 编码，未研究另一种展开指标的宽表。
7. 每个生成、封存、验证、查询阶段用新进程。固定数据重复封存 3 次；查询 3 轮，交替 SQLite/Parquet 顺序。DuckDB 单线程、内存上限 512MB；SQLite 使用当前配置。
8. 封存开始时 SQLite 已提交、checkpoint、关闭。测量增量封存成本；不是直接写 Parquet 的运行期吞吐对照。
9. 查询共享当前 `entities.decode_entities`，不比较两套不同的字段/公式。这里是受控数据库/解码实验，不是已经实现的 Parquet ResultReader。

## 体积、封存耗时与峰值空间

MB/GB 为十进制。编码时间包含读 SQLite、Arrow 构造、压缩、关闭、文件 fsync、目录发布和父目录 fsync；不含后续逐文件 SHA 与全量核对。
验证列为最后一次归档的**单轮**全量逐值核对时间，包含 SQLite integrity/foreign-key 检查；不是三轮验证中位数。
峰值列为源 SQLite 与正在生成 Parquet 等实验文件的逻辑大小；20ms 采样并补首尾测量，不承诺捕获任意瞬时峰值。

| 数据组 | SQLite MB | Parquet MB | 体积减少 | 编码/关闭/同步/发布中位数 s | 全量核对 s，单轮 | 封存峰值逻辑 MB |
|---|---:|---:|---:|---:|---:|---:|
| standard-100000 | 97.00 | 11.17 | 88.48% | 1.255 | 3.456 | 108.21 |
| varied-100000 | 106.16 | 15.18 | 85.70% | 1.289 | 3.451 | 121.37 |
| edges-64 | 0.88 | 0.09 | 89.44% | 0.164 | 0.023 | 1.00 |
| standard-1000000 | 978.69 | 107.48 | 89.02% | 11.887 | 35.012 | 1086.21 |

百万组：封存三轮为 14.412s, 11.341s, 11.887s。
编码中位数 11.887s 加单轮核对 35.012s，两段约 46.899s；不能将 11.887s 描述为包含完整验证的端到端封存中位数。
原始记录保存完整表/文件 hashes；这些 hashes 的计算和子进程启动也有成本，未混入上表编码列。

百万组封存时逻辑文件峰值 **1.086GB**，APFS 分配空间采样峰值 **1.102GB**；源文件与归档同时存在。
封存进程 RSS 采样峰值 **401.06MB**，进程高水位 **402.49MB**。这些是独立封存进程，不是压测客户端 RSS。
SQLite 保留原文件的 checkpoint 本轮为 **20.630ms**，不需要全量再编码；与 Parquet 增量封存时间不同，不能用本次结果声称实时写入更快。

来源生成期百万组 SQLite/WAL/SHM 逻辑峰值 982.62MB，Metrics 临时文件另有 1.373GB 的 250ms 采样峰值并已释放。
这两项处于不同采样序列，不能相加宣称实测同步总峰值；封存列不含已经释放的 Metrics 临时状态。

当前 fixture 使用更长、按 Run 隔离的公共 ID，库尺寸不直接与以前短 ID 的 867.79MB 百万 fixture 比较；本实验只比较同一已提交库与其归档。
标准组重复性较高，varied 组仍不代表任意高熵、超宽 metadata。不能外推固定压缩率或“300GB/周”的容量保证。

## 请求下钻与分页

以下为**百万组，复用连接**的中位数，单位 ms。ID 查询分别覆盖头部、多个边界位置、中间和尾部，三轮合计每类 30 样本；每个分页位置三轮 3 样本。
查询包含 SQL 物化与相同公开字段解码；分页为 50 条列表投影，不含 total-count 查询。HTTP、Catalog、完整 Reader 初始化校验、响应序列化不在本表范围。

| 操作 | SQLite ms | Parquet + DuckDB ms |
|---|---:|---:|
| Turn ID 完整详情 | 0.120 | 20.321 |
| Attempt 完整详情 | 0.084 | 15.473 |
| 首页，50 条 | 1.516 | 173.835 |
| 中间页，offset=500000 | 179.505 | 711.931 |
| 末页，offset=999950 | 350.666 | 748.354 |

新建连接与视图、第一次查询末尾 Turn 详情的合计中位数：SQLite **1.347ms**，Parquet **28.582ms**。
这是连接首次访问，**没有清空 OS 文件缓存**；封存和验证已经读取过文件，不能称为磁盘冷读。

Parquet 当前没有 request ID 二级索引，并保留多个规范化关系表，详情需要多次查询/解码；本轮具体候选较慢。
这不证明所有可能的 Parquet 布局均如此，也不以未实施的优化抵消已测差距。

## 跨 Run 查询

4 Run：十万标准、十万 varied、64 边界、百万标准，共 1,200,064 Turn。
SQLite 使用独立 Run 数据库 ATTACH/UNION ALL；DuckDB 对对应 Parquet 创建视图。所有公共 Run ID 独立，dictionary ID 在各 Run 内连接。
每轮新建连接；正式汇总先查询，明细扫描随后查询；两格式顺序交替。结果均核对一致。

| 操作 | SQLite 中位数 ms | Parquet + DuckDB 中位数 ms |
|---|---:|---:|
| 连接/ATTACH 或所有 Parquet 视图准备 | 4.044 | 64.496 |
| 正式指标点 + 定义查询，8172 行 | 16.352 | 12.653 |
| 全量明细扫描，按 Run/status 分组计数、usage 合计和时间范围，6 行 | 3218.528 | 271.188 |

正式指标读取已保存的窗口、值、单位/公式定义、availability/reason 和样本计数，不重新计算、合并或平均 P99。
两实现返回同一指标集合；Parquet 查询包含 SQL 排序，SQLite 集合在核对阶段排序，故不从这一小查询推导统一查询速度优势。
含连接准备的正式汇总首次读取，两段中位数约为 SQLite **20.395ms**、Parquet **77.149ms**，不是对端到端单次样本再取中位数。

跨 Run 明细扫描在本固定查询、复用已打开连接下约快 **11.87 倍**；保存的 SQL、逐轮时间和结果 hash 见脚本/原始记录。
扫描合计属于离线分析，不新增一套正式 Metrics 公式。

## 一致性结果

- 四组各 20 张表全量 SHA-256 核对，共 **6,009,499 行**；每列带类型编码，float64 按原始 bit 编码，null/int/text/BLOB 分开。不是只比总数或浮点近似。
- 三轮归档每个文件的 SHA-256、行数、schema、大小均相同，最后一轮再逐表与 SQLite 核对。
- 请求查询两侧复用同一 decoder，比较完整公开字典、metrics、metadata、measurement 和 usage；浮点 bit、嵌套 null 和缺字段保持区分。
- 明细、列表、跨 Run 指标与扫描查询结果 **0 差异**。边界组完整保留 72 Attempt、64 Turn/Session，所有窗口/分组/不可用原因随原表保留。
- 这证明本候选封存对这些源数据无损，不证明事务恢复、生产查询契约、七天清理、完整 CDF 或所有公式可由明细重算。

## 验证与复现

性能测量完成后再执行测试，未将测试/编译与测量同时运行。

- `uv lock --check`：通过。
- 实验闭环和全部四组正式数据一致性检查：通过。
- Ruff 与 `git diff --check`：通过。
- `uv run pytest`：**1292 passed、47 skipped，254.95 秒，无 warning**。跳过的是显式启用的真实服务/数据集/Alloy/性能门槛检查，不将其计为验收通过。
- 核心行数 10130，相对 HEAD 增量 **0**；生产目录/配置没有改动。既有核心预警是检查输出，不是新增 Python warning。

采样器使用项目已有 Observation extra 中的 `psutil`。全新环境先执行 `uv sync --extra observation`；该依赖用于独立实验采样，本实验不启动 Observer 或服务监控。

```bash
uv lock --check
uv run ruff check benchmarks/sqlite_parquet_comparison.py
uv run python -m benchmarks.sqlite_parquet_comparison
uv run pytest
```

可先用 `--requests 100 --large-requests 0 --repetitions 1 --output /tmp/sqlite-parquet-smoke.json.gz` 验证闭环。
实验数据库与 Parquet 位于任务独占 TemporaryDirectory，测量后清理；生成算法、参数、代码身份、原始逐轮记录和 hashes 保留，可重新生成。脚本没有注册 Plugin 或改变 ResultReader。

- [实验脚本](../benchmarks/sqlite_parquet_comparison.py)
- [原始记录](../benchmarks/reports/sqlite-parquet-comparison-2026-10-12.json.gz)

**后续存储决策需要考虑读取场景：本轮支持 Parquet 冷归档/扫描的候选方向，保留 SQLite 运行期和请求索引查询有明确依据。当前生产路径保持原状。**
