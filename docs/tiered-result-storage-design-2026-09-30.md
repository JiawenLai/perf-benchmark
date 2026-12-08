# SQLite 与 Parquet 分工方案：七天明细、永久汇总、可选观测

更新：2026-10-12。基线：`9bcdfa39` / SQLite schema 19。状态：**关闭 Observation 的最小闭环已实现并通过仓内验证**。
本轮实现 SQLite Saver 的最终封存、七天明细、永久 summary Reader、跨 Run SQL 和显式清理；公式与测量边界未改。
用户已明确：**SQLite 与完整 Parquet 请求明细均七天，汇总永久**。

## 1. 决策与实测依据

| 用途 | 存储 | 生命周期 |
|---|---|---|
| 运行期可靠提交、增量读取、失败/取消的部分结果 | 每 Run SQLite | 运行与收尾期间必选 |
| 按 ID 下钻、Attempt 历史、请求分页 | 同一个 SQLite | Run 结束后七天 |
| 无损明细归档、跨 Run 明细扫描 | 每 Run Parquet details | 与 SQLite 共用七天期限 |
| 正式汇总、既定分组/趋势、长期比较 | 每 Run Parquet summary | 永久 |
| CPU/GPU/服务采样、采样 Trace | 实际启用的 Observation 与既有诊断后端 | 独立诊断保留策略 |

依据见 [对照实验](sqlite-parquet-comparison-2026-10-12.md)：

- 百万 fixture：SQLite 978.69MB、完整 Parquet 镜像 107.48MB，体积减少 89.02%。
- Turn ID 下钻中位数：SQLite 0.12ms、Parquet 20.32ms；末页 350.67ms、748.35ms。
- 跨 4 Run 明细扫描：SQLite 3.22s、Parquet 0.27s。
- 编码/关闭/fsync/发布中位数 11.89s，另有单轮全量核对 35.01s；逻辑文件峰值 1.086GB。
- 四组 20 张表、6,009,499 行及公开查询结果一致；未测试生产清理、恢复或拆分后的永久 summary。

SQLite 保留索引查询职责，Parquet 承担封存和批量分析。不能把固定压缩率当容量保证。
永久汇总的小查询不能套用明细扫描加速倍数；实验中 Parquet 连接/视图准备成本更高，拆分后的启动延迟须另测。

## 2. Run 结果组成与版本

```text
Engine → Metrics → Saver → SQLite 可靠提交
                              │
                  全部正式收尾写入完成、冻结
                              │
                   分批封存、校验、整体发布
                              │
            ┌─────────────────┴───────────────────┐
            ▼                                     ▼
    Parquet summary，永久                 Parquet details，七天
    条件/统计/分组/正式趋势                    完整请求事实

短期请求下钻 → SQLite，七天      跨 Run 明细分析 → Parquet details
长期报告/比较 → Parquet summary
Observation 开启时 → 独立诊断采集；关闭时正式路径照常完成
```

每 Run 独立目录，明确区分能清理和永久保留的内容：

```text
runs/<run_id>/
  access.lock                 本地租约登记、封存、清理的短时互斥锁
  leases/                     临时读者租约，不保存测量事实
  hot/
    results.sqlite            活动时还可能有 WAL/SHM
  archive/
    summary/
      artifact_info.parquet   归档身份、源版本、期限、文件校验信息
      ...                     正式汇总表及所需定义
    details/
      ...                     完整请求表及所需关联/字典
```

暂存位于同一文件系统的任务独占目录；校验成功后整体发布 `archive/`，查询不发现半成品。
不创建并行 `run.json` / `summary.json` 正式事实，不永久保存正文、凭据或完整原配置。
工作台托管任务在任务目录以 0600 权限保存私有启动快照 `.replay.yaml`，下载名为 `launch.yaml`。它包含运行配置和表单提供的凭据，服务端托管密钥保留环境变量引用。启动任务的浏览器通过任务控制接口预览或下载。快照随任务删除，或在任务结束七天后清理。它独立于正式结果及启动后即删除的临时 `.launch.yaml`。指标 CSV 和缺失时生成的 HTML 从 ResultReader 读取，临时文件随下载释放。
本方案针对当前本地结果根目录，不增加远端对象存储、分布式锁或全局数据库。

`artifact_info` 是窄存储描述，不建立第二套统计，至少保存：

- Run ID、源 SQLite database identity、最终 committed revision、归档格式和测量契约版本。
- 正式 Run 结束时间、统一 `detail_expires_at`、归档发布时间。
- summary/details 的精确文件集合、schema、行数、内容 hash、依赖关系。
- 永久/短期职责，以及实际保存的观测启用状态与低频覆盖概要。

文件 hash 列表覆盖被描述的数据文件，不要求描述文件包含自身 hash；描述自身通过 schema、完整性及与永久 Run/source 标识的一致性校验。永久部分校验只依赖永久文件，短期文件过期后的预期缺失不会使其失效。

Catalog 从目录和小描述重建，只缓存有界元数据。归档与保留的 SQLite 固定为同一源版本，不混读不同版本。
字典 ID/内部主键只在 Run 内有效；跨 Run 以 Run/source identity 隔离关联，不能仅按 `definition_id` 全局连接。
格式/测量契约不兼容立即拒绝，不增加旧格式兼容、migration 或查询失败后换后端的 fallback。

## 3. 永久 summary 独立可读

永久保存已经计算、已经提交的正式记录：

1. Run/Trial 身份、状态、脱敏条件、数据集/模型/软件标识、版本与最终计数。
2. typed load/resource/stop/drain、offered/admitted/completed、终止原因、comparison/repetition/sweep 和负载资格。
3. 正式窗口、MetricPoint、GroupedMetricRecord、既定时间桶趋势、指标定义与比较记录。
4. 数值、单位、公式版本、窗口/统计分母、availability/reason、valid/expected/missing sample count。
5. 解释这些记录所需的低频来源、生命周期、诊断覆盖概要与明细期限。

只永久保留这些记录实际引用的定义。请求画像、计划、逐请求错误/指标字典和扩展属于 details；共享定义分别保存所需子集。
永久表不得引用到期后会删除的请求表或字典。Run/Trial 计数在收尾明确保存，长期 Reader 不扫描请求表重新求计数。

发布前执行 **summary-only 核对**：完全不打开 SQLite/details，仍能展示正式汇总、分组、既定趋势与实验比较，逐值匹配同源版本。
Metrics 拥有公式；封存只编码/校验，Reader 只恢复/查询，Exporter 只展示。
完整 ITL/occupancy 等中间状态按既有生命周期释放，归档不创造重算所有公式的能力。

不永久保存全部 Session/Turn/Attempt、逐请求 metadata、每个 Trace ID 或输出事件。
七天后任意请求审计、未预先计算的窗口/分组和完整请求 CDF 不可用。明确保存的分布表示才能支持对应查询，近似必须标注。
不平均各 Run 的 P99 冒充合并分位数；缺少分布/明细时明确不支持。
永久空间仍随 Run、Trial、分组和正式时间桶增长，不能承诺每 Run 固定几 KB。

## 4. 生命周期与封存

### 4.1 运行、收尾与冻结

- 现有 Metrics/Saver 8192 队列、100 条/100ms 批次、单 writer、事务、flush、部分结果语义不变。
- 运行中可靠写 SQLite，不向两个 sink 双写核心事实。
- 请求停止/drain 后完成 Metrics，Saver 确认提交；全部需要归档的 Run/Trial/Stage 生命周期和低频结果写入也须完成。
- 开启 Observation 时按既有有界关闭契约保存覆盖概要；关闭时跳过诊断步骤。
- 最后正式写入完成、writer 关闭后记录源 identity/revision，冻结该 Run；之后不再修改正式 SQLite 数据。

归档不能插在收尾中间、随后又写入新正式状态。调用位置须覆盖 Coordinator/Saver 最终收尾；当前 `backend.finalize()` 返回点不能自动等同于最终冻结点。
应用可显示归档 pending/failed/ready，这是结果存储可用性，不新增领域层级或 Stage，不替换 Run/Trial/Attempt 状态。

### 4.2 封存流程

1. 每个已冻结 Run 只有一个归档任务；同 Run 封存/清理互斥，本机封存串行，在独立工作线程/进程执行。
2. 按当前类型化契约分批编码 summary/details，复用 PyArrow、DuckDB、现有读取边界，不全量构造 Python 字典列表。
3. 关闭文件，核对身份/关系、数量、schema、int64 纳秒、float64、null/缺字段、usage/扩展、指标/定义/可用性。
4. 全量无损校验与 summary-only 校验通过，写描述、同步文件/目录，再原子发布完整归档。
5. Catalog 只接受完整归档；summary 成为永久汇总来源，**SQLite 继续保留至七天，承担请求索引查询**。

发布确认前 SQLite 是正式来源；发布后两份数据都冻结为同一源版本，读取职责固定，未增加指标计算。
封存失败保留 SQLite，报告归档失败原因和非成功交付，不能因压缩文件已经生成而删除源数据。
失败/取消同样封存已有正式部分和相应状态。崩溃/未完成收尾的 Run 先恢复或确认部分结果，不当成完整成功 Run。
重复任务只确认同版本完整归档或重建未发布暂存，不能覆盖不同源版本的已发布结果。
完整封存时间包含验证；编码、同步、全量核对、永久部分核对、发布分别报告。
本机还有正在测量的 Run 时延后压缩、全量校验等重工作，避免资源竞争污染测量；延期和任务排队属于应用层。

## 5. 七天期限与清理

### 5.1 同一个到期时间

```text
detail_expires_at = 正式 Run.finished_at（UTC） + 604800 秒
```

从 Run 结束算，不从访问、封存完成、导出或重试时间算；SQLite 与 Parquet details 共用该期限。
运行中的 Run 没有到期时间。结束时间缺失的异常 Run 标记期限未知，恢复/确认前不自动删除，不根据目录日期推断。
晚封存不重新获得七天；封存时已过期的 Run，永久部分验证成功后可直接进入清理。
诊断后端保留期独立，不改变正式数据期限。

### 5.2 删除资格

只有全部满足才能释放两份全量明细：

1. Run/writer 已结束、冻结，未处于恢复或重新封存。
2. 当前 UTC 已达到唯一的明细期限。
3. 同源 summary 完整发布，schema/identity/hash 和 summary-only 读取检查通过。
4. 没有仍访问该 Run 明细的受控读者，清理者持有 Run 清理登记锁。

未封存、永久部分损坏/缺失、期限未知或读者未释放时跳过删除，报告原因、占用和延期。
这些受保护数据可能超过七天物理保留；不能为磁盘上限删除唯一正式副本。容量不足采用现有持久化故障语义，保留已提交事实。

### 5.3 逻辑到期与查询竞争

- 到期拒绝新的下钻/跨 Run 明细读取并返回 `detail_expired`；文件尚未删除也不重新开放。
- 已开始查询持有明细租约；底层 SQL/文件工作停止、资源关闭后才释放。HTTP 取消不等于 reader 线程退出。
- 交互查询初始建议明确的 30 秒预算；超时取消 SQLite/DuckDB 并等待工作停止，不能先释放租约后继续访问文件。
- 跨 Run 明细查询确定 Run 集合/source version，按 Run ID 顺序登记全部租约，再执行固定快照。任何选中 Run 已过期/缺失，默认拒绝完整查询并列原因，不静默少算 Run。
- summary-only 查询无需明细租约，因为永久文件不参与清理。

锁登记、文件检查和数据库操作都在工作线程/进程执行；同一资源 owner 持有和释放租约。应用请求取消后仍须等待该 owner 停止，不能在 event loop 同步等待文件锁。

复用项目已有 `filelock` 和结构化资源管理。本地多进程租约：

1. `access.lock` 只互斥登记/释放、封存交接、清理判定，不排他锁住整段 SQL，保持同 Run 查询并发。
2. 每个明细操作登记独立 UUID 租约文件，全程持有它的 FileLock；不同读者使用不同文件。
3. 清理者在 Run 登记锁内非阻塞探测所有租约锁；有活跃锁就延期，未锁定残留可回收，依据锁状态判断崩溃释放，不猜测 PID。
4. 读者在底层结束后通过登记锁释放并移除租约。登记锁位于永久根目录，不能随 hot/details 删除。

产品 Reader/API/CLI 明细入口必须经过此边界；外部绕过直接打开原始文件的行为不属于受控租约。

### 5.4 物理清理与恢复

取得资格后将 `hot/`、`archive/details/` 分别移入任务独占待删除位置，再移除文件；保留根目录、summary、存储描述。
中断后按同一 Run/source/期限描述继续回收。部分删除不改变永久汇总，也不重新开放过期请求。
只操作自有 Run 的精确热数据/明细目录，不递归删除根目录，不按日期通配删结果。
SQLite 主文件与 WAL/SHM 在 writer、读者关闭后一起处理；不在活动库上逐行 DELETE/VACUUM，不重写永久 Parquet 来清理请求。
待清理 Run/字节数、延期/失败原因须在应用层可见，失败可重试。磁盘实际释放受文件句柄/文件系统影响，七天不是立即释放空间的承诺。
逻辑到期即时生效；物理清理由结果服务启动扫描及结束 Run 的到期任务驱动，运行时采用固定的低频扫描，不依赖 Observer。CLI 单次运行的进程退出后不会自动醒来，必须由运行中的结果服务或显式清理入口完成；不能只写 TTL 字段就声称磁盘会自行回收。具体周期初始采用每小时一次，扫描只登记资格；重校验与大批量释放安排在本机没有测量任务的时段。

## 6. Reader、报告与跨 Run 路由

| 操作 | 运行中 / 尚未封存 | 封存就绪、七天内 | 七天后 |
|---|---|---|---|
| 增量当前状态/运行事实补读 | SQLite | 如需补读仍用 SQLite | 请求级补读过期 |
| 请求 ID 下钻、Attempt 历史、列表 | SQLite | SQLite | `detail_expired` |
| 正式汇总、既定分组/趋势、报告 | SQLite 已提交视图，标记运行/部分状态 | Parquet summary | Parquet summary |
| 跨 Run 正式比较 | 仅已冻结的可用正式记录 | Parquet summary | Parquet summary |
| 跨 Run 明细扫描 | 不加入完整归档分析 | Parquet details + 所需 summary 关联 | `detail_expired` |

路由由操作/生命周期决定，不增加后端切换配置。运行中不能伪装为最终比较结果。
七天内 SQLite 损坏/丢失，下钻明确不可用，不静默改走 Parquet；已验证永久汇总仍独立可读。
未就绪归档显示 `archive_pending/failed`。期限前文件缺失是损坏/不可用，不能冒充正常过期。
期限后描述中的 details 位置/hash 是历史关联，预期缺失不影响 summary 验证。
summary 查询只绑定必要永久表/定义，不为小查询打开全部请求表。复用有界 Catalog 与现有服务准入，不缓存越过期限的明细文件句柄。
数据库工作仍在工作线程/进程；展示、缓存、导出不进入请求计时路径。
缺失/过期返回明确可用性，不以零值或空列表冒充没有请求。

## 7. Observation 关闭与诊断边界

| 能力 | Observation 关闭 | 开启、Trace 关闭 | 开启、Trace 开启 |
|---|---|---|---|
| SQLite 可靠保存、七天下钻 | 完整 | 完整 | 完整 |
| Parquet 明细封存、七天扫描 | 完整 | 完整 | 完整 |
| 永久正式汇总/既定趋势/比较 | 完整 | 完整 | 完整 |
| CPU/GPU/服务诊断 | 本 Run 未采集 | 按实际来源和覆盖 | 按实际来源和覆盖 |
| 诊断 Trace | 未启用 | 未启用 | 按采样、导出与后端覆盖 |

正式归档/清理的生命周期独立于 Observer。关闭时不启动诊断 SDK、子进程、采样/IPC，不等待 Alloy、监控/Trace 后端或 S3 就绪/关闭回执。
观测开关来自初始冻结的低频条件；summary 保存启用状态和实际覆盖。异常恢复无法确定时标未知，不推断为关闭或覆盖完整。
诊断失败/超时保存覆盖缺失，不阻塞正式提交，不把诊断丢包当核心事实丢失。
正式时间桶由 Metrics 计算、Saver 保存，永久留在 summary；不依赖抓取或采样 Trace，不随诊断过期删除。
外部独立监控可能继续采样，不能据此宣称本 Run 开启观测或得到逐请求 GPU/queue/prefill/decode 归因。
事后不能补回未采集样本、跨服务 Span、已释放输出事件。七天后请求级 Observer 重放不可用，报告/比较仍可用。
当前 `--tui` 开启基础 Observation；本轮不设计关闭 Observation 的新 Live TUI 入口，普通正式读取/离线报告独立。

## 8. 容量与所有权

七天内同时保留完整 SQLite 与 Parquet，用索引换下钻延迟、用列式布局换扫描能力。
百万 fixture 的两份表示约 1.086GB；永久 summary、暂存、活动 Metrics 状态、受保护延期数据另计。压缩不能消除 SQLite 占用。
容量按七天内各 Run 的 SQLite + details、全部永久 summary、活动/封存暂存和未清理受保护数据核算。
长 Run 不参加七天清理，不能承诺固定总磁盘上限。拆分后的尺寸、启动成本、清理延迟与负载干扰尚未实测。

- Metrics：唯一公式/聚合所有者，时间点、单位、分母、unavailable 语义不变。
- Saver/公共结果生命周期：可靠提交、全部正式收尾写入、源版本冻结与封存条件。
- 归档/保留服务：对冻结事实编码、验证、发布、租约、七天清理与存储可用性；不负责调度或指标公式。
- Reader/结果服务：同源版本、永久/短期依赖隔离、Run 内 ID、到期/缺失和查询资源。
- Exporter：从 Reader 派生展示，不建立永久权威或另算 Metrics。
- Observation：可选诊断，不触发正式封存、决定清理资格或提供永久汇总必需数据。

AGENTS.md 已同步运行期 SQLite、同源封存与永久汇总的职责。
八个 Stage、四级领域、Host/Plugin 和 Stage 终态保持原契约。公共持久化/Reader/生命周期按责任计入核心。
当前核心 10144 行（本轮增加 14 行开关/时钟事实与归档交付错误语义），低于 10200 硬门槛。具体 SQLite 存储策略位于已有 Saver Plugin，不移动公共能力规避预算。

## 9. 后续实施顺序与验收

按同一目标架构推进；下列最小闭环已接入生产 SQLite Saver，全面诊断/恢复与压力验证继续按后续门槛执行：

1. 关闭 Observation：Run → SQLite → 全部收尾/冻结 → summary/details 校验发布 → SQL 下钻/Parquet 分析。
2. 永久读取与清理：summary-only 报告/比较，共用期限、租约、到期反馈、幂等删除与恢复。
3. 可选诊断：开启/关闭/退出/超时/Trace 不采样时正式数据一致，诊断覆盖独立展示。

验收必须覆盖：

- 同源逐值/关系一致；失败、取消、重试、非流式/非文本、null/缺字段、插件扩展不丢失。
- 移除两份明细后永久计数、条件、定义、分组、趋势、资格与比较仍一致，无悬空引用。
- 期限前/等于/之后、晚封存/重封存、运行中、缺结束时间不续期、不误删、不静默少算 Run。
- 编码、同步、验证、发布、删除各阶段故障/崩溃与永久部分损坏，保留唯一正式副本并正确展示可用性。
- 活跃下钻/跨 Run 扫描、取消但线程未停、进程崩溃、服务重启与清理竞争，租约正确释放且清理可重试。
- 无 Observation SDK/诊断平台时保存、读取、永久汇总、清理独立可用；开启诊断不改变公式/归档资格。
- 重测拆分体积、含校验封存时间、双副本空间、下钻、扫描、小汇总启动，以及封存/清理对同机测量的影响。
- 既有 C1000/4、完整消费者和测量准确性门槛不变，离线压缩/扫描不能替代验收。

本轮仅完善统一方案。清理器、租约、永久数据集、故障恢复与新 Reader 尚未实现或验收。


## 10. 本轮实际落地范围

当前保留 saver `path` 的直接 SQLite 文件语义，每 Run 必须使用独立路径；长期目录布局为：

```text
results/run-001.sqlite
results/run-001.sqlite.archive.lock     短时登记锁
results/run-001.sqlite.archive.seal.lock 封存/清理互斥；下钻不持有此锁
results/run-001.sqlite.leases/          每个读者独立的文件锁
results/run-001.sqlite.archive/
  summary/artifact_info.parquet
  summary/run_totals.parquet            最终计数，受文件 hash 校验
  summary/...                          原正式低频表和所需 metric_definitions
  details/...                          完整请求关联表和请求字典
```

这是当前配置的正式布局。第 2 节的 `runs/<id>/hot/` 示例是组织方式，不新增兼容路径或配置层。

网页提交的任务使用 `runs/<任务ID>/` 包住这一布局，其中数据库名为 `results.sqlite`，
归档为 `results.sqlite.archive/`。登记、任务日志及配置启用的 HTML 报告同目录保存。
带控制功能的工作台按小时执行七天明细清理；用户在详情页确认后可另行删除整个已结束任务。
任务身份、目录结构和读写保护见[工作台说明](workbench.md#从网页启动一次-run)。

启用 SQLite Saver 的 `body_store` 后，当前 Run 增加成组校验的可选检查表。封存时以 `inspection_schema=1` 标记，`inspection_counts` 进入永久 summary，逐 Attempt 的 `inspection_verdicts` 和 `inspection_conflicts` 进入七天 details。正文在 Run 目录的 `response-bodies/` 下单独管理，不封存到 Parquet。默认逐条删除已提交自动判定的正文，剩余文件随工作台任务删除。普通 Run 沿用 schema 24 / archive 2 的既有表和文件清单。[响应检查与正文保留](../examples/response-inspector.md)

2026-11-11 新增独立响应检查：schema 23 / archive 2 将无正文 `response_quality`
表归入七天 details，`response_quality_totals.parquet` 归入永久 summary。
期望数来自已提交 Attempt 与检查器配置；质量先到、缺失及 unmatched 均参与同源校验。
封存前等待质量收尾及批提交 receipt；临时正文不进入归档。质量明细到期不重设
`Run.finished_at`，永久覆盖汇总仍独立可读。详见 [独立响应检查](response-quality.md)。
封存由具体 SQLite Backend.close 在最终写入和数据库关闭后执行，失败/取消的部分结果也封存。归档交付失败以 ResultArchiveError 单独报告，不改写已提交的 benchmark 状态；正式 Stage 尚在 started 时拒绝手动封存。
本地 cache 只登记 writer 租约和待封存源路径，不保存结果事实；存储锁实现同机串行封存与活动 writer 延期。
当某 Run 因其他活动 writer 延期返回时，SQLite 仍为正式来源；最后一个 writer 关闭后处理队列，
进程中断或延期封存失败时可通过 `results archive` 重试，未发布归档不参加物理清理。

所有原表按固定 Arrow int64/float64/string/binary 分批编码，并将 Parquet 全量读回与源类型化内容 hash 核对。
summary 再通过既有正式记录解码器逐值核对，独立于 SQLite/details。运行开始保存 `observation_mode`；关闭时仍保存无 SDK 的 ClockAnchor 与冻结设置，让正式曲线/请求计时可定位到 Unix 时间。缺失时标未知，不从缺少采样推断关闭。
`artifact_info` 保存源 identity/revision、版本、结束时间、期限、精确文件清单/行数/schema/hash；不包含正文。
完整发布采用同文件系统暂存、文件和目录 fsync、原子 rename。重复封存拒绝不同版本，已发布版本禁止重新写入。

Reader 依明确生命周期路由：发布前 SQLite；发布后 summary Parquet，请求点读仍为源 SQLite。
点读缺 SQLite 时明确 unavailable，完整 Parquet 明细不充当点读替代。Catalog 在热文件/归档同时存在时按同源位置登记一次。
`results analyze` 的 summary SQL 复用每 Run 定义，避免局部字典 ID 跨 Run 串用；完整明细查询注册全部租约并拒绝任何缺失/到期 Run。
七天逻辑期限统一来自 Run.finished_at；显式 `results cleanup` 检查永久 hash、独立读取、版本和读者后幂等删除两份明细。

本轮尚未交付：30 秒 SQL 中断预算、服务自动清理调度、端到端跨进程故障注入和开启 Observation 的完整诊断验收，
以及真实负载下的同机压力对照。拆分后的百万级体积、含校验封存、公开 Reader、HTTP 和清理后永久读取已完成离线复测，见[性能报告](tiered-result-storage-performance-2026-10-12.md)。现有成熟测量/执行门槛继续保留；离线复测不代表真实负载干扰门槛已验证。


### 本轮验证记录（2026-10-12）

- `uv lock --check`、相关源与测试 Ruff 检查、`git diff --check` 通过；没有新增依赖或兼容层。
- 最终 `uv run pytest -q --tb=short`：**1307 passed, 47 skipped，275.49 秒**，无 pytest warning。
- 核心 **10144 行**，相对 HEAD 增加 14 行，低于 10200 硬门槛。
- 真实 Coordinator/原生 HTTP 执行链连接 Mock 服务，明确关闭 Observation：自动封存发生在最终 Exporter Stage 完成之后；HTTP Run 开关、七天请求/Attempt 下钻和固定桶查询正常。
- 独立进程禁止导入 Observation SDK，仍完成 SQLite → Parquet → 到期清理 → 永久读取与 SQL 分析。
- Standard Metrics 正式记录逐值比较；int64 大于 2^53 的边界、null/缺样本、单位/公式/availability、跨 Run 字典 ID 冲突、分组/趋势均一致。
- 边界 fixture 64 Turn / 72 Attempt 覆盖重试、失败/取消、非流式/非文本和 null；数据在 Metrics 之前构造，封存不改事实或公式。
- 删除 SQLite/details 后，正式 compare 与永久记录保持一致；源缺失不改走 Parquet 点查，到期拒绝整个跨 Run 明细查询。
- 活跃租约、永久损坏、未知期限、源版本改变、未完成 Stage、封存失败、重复删除及多 writer 延期均验证；同源 writer 和追加第二个 Run 被拒绝。
- 47 项跳过包含需显式启用的真实服务/外部数据集、监控栈及性能门槛；这些功能测试不证明真实模型性能或完整监控故障矩阵；百万级新路径离线性能另见[复测报告](tiered-result-storage-performance-2026-10-12.md)。
- 未 commit；此前对照实验脚本、原始测量报告及研究记录保持原样。

### 百万级离线复测补充（2026-10-12）

生产封存三轮中位数 32.305 秒，含源校验、全量读回、summary 独立校验及发布；百万组永久 summary 56,774 字节，七天 details 107.487MB，SQLite 978.698MB。四组 6,009,507 行和公开查询核对零差异，实际删除两份明细后永久读取一致。固定 4 秒 HTTP 门槛下，20 个并发接口三轮最慢 2.152 秒。

该复测各路径使用本轮同一份冻结源，旧数据库已清理，未做跨轮字节级同源比较。完整口径、查询开销与未验收项见[性能报告](tiered-result-storage-performance-2026-10-12.md)。

续接后再次全量验证：`uv run pytest` 为 1307 passed、47 skipped，278.62 秒，无 pytest warning；锁文件、变更 Python Ruff 和 diff 检查通过，未 commit。

### 正式查询优化补充（2026-10-12）

同一份保留冻结源的两版六样本对照：百万请求首页 1612.304 → 17.525ms，末页 1871.286 → 16.819ms，中间页 1736.594 → 609.180ms；Run 正式指标 13.812 → 5.103ms。仅调整永久视图准备和请求 count/排序/反向取页，schema、事实/指标、精确 total、租约和 4 秒门槛不变；65 类返回结果及 72 个源/归档文件指纹一致。细节与边界见[正式查询优化](result-reader-query-optimization-2026-10-12.md)。

查询优化最终全量验证：1314 passed、47 skipped，282.76 秒，无 pytest warning；锁文件、变更 Python Ruff、diff 检查及冻结数据指纹验证通过。未 commit。

### 中间页查询优化补充（2026-10-12）

在同一读事务中按实际关系表证明每个 Session 恰有一个 Turn 且 ordinal 唯一，再于 Session 覆盖索引中先执行 offset/limit；目标页之外不再逐条关联/排序。百万组中间页六样本中位数 583.220 → 184.395ms；65 类普通查询及 14 类边界矩阵结果一致，72 个冻结文件指纹不变。资格证明本身仍为线性扫描，不称为常数时间分页。详见[中间页查询优化](middle-page-query-optimization-2026-10-12.md)。

中间页优化最终验证：1321 passed、47 skipped，275.61 秒，无 pytest warning；锁文件、全部变更 Python Ruff、diff、冻结文件和最终代码指纹检查通过。未 commit。


2026-10-12 工作台只读部署校验补充：正式SQLite/Parquet仍只读；reader租约、访问互斥和seal互斥放入共享的result-sealing协调根，按规范化源路径hash隔离。读者/写者/cleanup必须共享同一协调根；升级时统一切换读取与写入组件。没有旧协调路径兼容、事实migration或保留期变更，详情清理仍必须先校验永久汇总、源身份并确认无活跃租约。详见[工作台说明](workbench.md)。
