# Unified Trial Window Statistics and Reporting

Status: ready-for-agent

## Problem Statement

当前性能报告中，同一指标的均值、分位数、吞吐和稳态结果分散在多个 Console 区块、HTML 表格和导出格式中，有的指标重复打印，有的统计值只出现在某一种报表里。用户无法在同一视图中比较整个 Trial、尾部 30 秒、去掉初始负载波动后的区间、steady 和 steady 内部核心区间。

均值口径也不足以表达 LLM 推理负载。AM、HM、Token-WM 和双侧 10% Trimmed AM 有不同含义；TPOT Token-WM、Decode throughput Token-WM 和 Trial 总 output throughput 更不能互相替代。如果分位数在不同路径使用不同插值方式，或者稀疏窗口悄悄回退到 overall，Result Projection 就无法重现和审计。

用户需要一个集中、完整、可比较的 `Metric × Statistic × Window` 统计矩阵，让 Console、Trial HTML、Run Comparison HTML、CSV 和 XLSX 共享同一份统计事实，且在数据不可用时明确显示 unavailable，不伪造数值。

## Solution

由 Result Processing 从 Persisted Run Facts 生成 formula v6 Result Projection：对每个 Trial 固定生成 `overall`、`last30s`、`drop_first_20pct`、`steady` 和 `steady_core` 五个时间窗口，并将窗口边界、时长、availability 和 unavailable reason 与规范 metric points 一起持久化。

所有适用的性能指标统一输出 `n`、`eligible_n`、`am`、样本标准差、双侧 10% `tm`、离散分位数、Min 和 Max；吞吐类指标在适用时增加 `hm` 和 `twm`。分位数使用 NumPy `inverted_cdf` 口径，不线性插值。TPOT 和 Decode throughput 的 Token-WM 分开计算，均使用每请求的 decode token 数作权重，不将它们等同于 Trial output throughput。

所有 Post-process Execution 从同一批 versioned metric points 读取数据。Console 显示三张集中矩阵；Trial HTML 提供分组、折叠和筛选；Run Comparison 将 Sweep Point robust evidence 与 Trial Statistics 分层，并以第一个 Run 为 baseline；CSV 和 XLSX 使用规范统计长表，Attempt/request 明细通过独立的 `requests-csv` 显式导出。

## User Stories

1. 作为 benchmark 用户，我希望在同一张矩阵中看到所有性能指标，以便不必在多个重复区块之间寻找数值。
2. 作为性能分析者，我希望横向比较同一指标在五个时间窗口中的结果，以便识别预热、尾部和稳态差异。
3. 作为 Trial 用户，我希望 `overall` 覆盖完整 measured 区间，以便获得全负载结果。
4. 作为尾部观察者，我希望 `last30s` 使用 Trial 最后最多 30 秒，以便看到运行结束前的负载表现。
5. 作为历史报表用户，我希望继续使用 `drop_first_20pct`，以便保留去掉 measured 开头 20% 时间的独立视角。
6. 作为 capacity 分析者，我希望 `steady` 使用 occupancy policy 实际识别的连续稳态区间，以便不用配置目标值冒充实测稳态。
7. 作为稳态分析者，我希望 `steady_core` 按 steady 墙钟时间去掉首尾各 10%，以便降低进入和退出稳态时的边界影响。
8. 作为审计者，我希望每个窗口保存精确开始、结束和时长，以便解释统计值的时间范围。
9. 作为审计者，我希望不可用窗口明确记录 reason，以便区分无样本、稳态太短和其他数据条件。
10. 作为结果使用者，我希望稀疏或不可用窗口不回退到 overall，以便不把伪造的稳态结果用于容量结论。
11. 作为指标用户，我希望看到 `n` 和 `eligible_n`，以便同时理解有效样本数和可计算总数。
12. 作为统计用户，我希望看到 AM 和样本标准差，以便同时判断中心水平和波动。
13. 作为统计用户，我希望单样本标准差显示 unavailable，以便不把未定义的样本标准差误当为零。
14. 作为异常值分析者，我希望看到双侧 10% Trimmed AM，以便与未截断 AM 直接比较。
15. 作为统计用户，我希望保留 P1/P5/P10/P50/P90/P95/P99 和 Min/Max，以便观察分布两端与中间区间。
16. 作为可重现性用户，我希望分位数总是真实观测值而不是线性插值，以便结果与明确的 NumPy 口径一致。
17. 作为 Decode throughput 分析者，我希望同时看到 AM、HM、Token-WM 和 Trimmed AM，以便从不同权重视角理解逐请求解码速度。
18. 作为 TPOT 分析者，我希望 Token-WM 按每个请求的 `completion_tokens - 1` 加权，以便长解码请求按实际 decode token 数贡献权重。
19. 作为吞吐分析者，我希望 Decode Token-WM 保留为逐请求 decode throughput 的独立统计，以便不把它误解为 Trial 总 output throughput。
20. 作为负载分析者，我希望请求吞吐、token 吞吐、cache、goodput、Session 和并发指标也进入同一窗口矩阵，以便完整观察负载。
21. 作为并发分析者，我希望并发值由裁剪到窗口内的 in-flight 时间积分得到，以便跨越窗口边界的 Attempt 只贡献窗口内时间。
22. 作为请求分布用户，我希望只有 started 和 completed 都落在窗口内的请求进入该窗口分布，以便窗口口径明确且不部分计入一次请求。
23. 作为 Result Projection 审计者，我希望 metric points 使用规范短统计名，以便 SLO、导出和报表不再依赖各自的 alias。
24. 作为报表用户，我希望 Console 只有少量主题清晰的表格，以便避免指标零散且重复打印。
25. 作为 HTML 报表用户，我希望按指标分组、折叠并搜索统计行，以便在完整保留统计的同时快速定位目标项。
26. 作为移动端报表用户，我希望宽表只在自身容器内滚动，以便页面本身不横向溢出或重叠。
27. 作为 Run Comparison 用户，我希望默认看到全部指标和统计值，以便不必事先选择少数 metric 才能导出。
28. 作为 Run Comparison 用户，我希望第一个 Run 始终是 baseline，以便 CSV/XLSX 相对变化百分比的参照点确定。
29. 作为 Sweep 审计者，我希望 Point Summary robust evidence 与每个 Trial Statistics 分层显示，以便不把跨 repetition 统计与单 Trial 分布混在一起。
30. 作为 CSV 用户，我希望统计 CSV 使用每行一个 Trial/window/metric/statistic 的长表，以便稳定导入数据库和分析工具。
31. 作为请求审计者，我希望 Attempt/request 明细通过 `requests-csv` 独立导出，以便统计长表不再混入不同粒度的原始明细。
32. 作为 XLSX 用户，我希望统计、请求明细和 metadata 分开成 sheet，以便人工浏览和后续分析都有清晰边界。
33. 作为 Post-process Execution 维护者，我希望 Console、HTML、CSV、XLSX 从同一份 metric points 读取数据，以便不在显示层重复实现统计公式。
34. 作为 schema 维护者，我希望新统计口径使用明确的 schema 和 formula identity，以便报告不混读不同版本的 metric points。
35. 作为配置用户，我希望过时统计名、CLI metric 选择参数和窗口 fallback 被直接删除，以便系统只有一套当前契约。

## Implementation Decisions

- Result Processing 是所有正式统计的唯一所有者。Online Observation 只用于进度和诊断，不参与正式统计矩阵、quality 或报告数值。
- Result Projection 从 Persisted Run Facts 生成 versioned metric points。`metric_points` 是指标与统计值的唯一权威，`trial_windows` 是窗口边界、时长和 availability 的唯一权威；显示层不重新计算公式。
- 当前唯一可写结果 schema 为 v7，当前统计公式为 v6。公式升级替换该 Trial 的旧统计点，报告只读取当前 projection formula identity。
- 不支持历史 schema migration、adapter、alias 或 runtime fallback。非当前 schema 的非空结果库必须重新生成，过时名称和布局直接删除。
- 窗口顺序固定为 `overall`、`last30s`、`drop_first_20pct`、`steady`、`steady_core`。`overall` 使用完整 measured bounds；`last30s` 使用尾部最多 30 秒；`drop_first_20pct` 去掉 measured 墙钟时间开头 20%。
- `steady` 来自冻结 occupancy policy 识别的有效边界。`steady_core` 在 `steady` 墙钟时间上去掉开头和结尾各 10%，与按指标值排序后做 Trimmed AM 是两个独立口径。
- 窗口无效时保存 `available=false` 和明确 reason。不将 overall 或其他窗口复制成替代数据，不保留可配置 fallback。
- 请求级分布只纳入 started 和 completed 完整落在窗口内的成功请求。时间积分类并发指标将每个 in-flight interval 裁剪到当前窗口后积分，因为并发的口径与请求分布不同。
- 基础离散分布固定输出 `n`、`am`、`std`、`tm`、`p1`、`p5`、`p10`、`p50`、`p90`、`p95`、`p99`、`min`、`max`。投影另保存 `eligible_n`，适用的吞吐指标另保存 `hm` 和 `twm`。
- 统计实现直接使用 NumPy。AM 使用 `mean`；样本标准差使用 `std(ddof=1)`；单样本标准差为 unavailable；Min/Max 保留。
- 双侧 10% Trimmed AM 先排序，然后从两端各删除 `floor(n * 0.1)` 个样本；样本不足 10 个时不删除样本，不做分数样本或边界插值。
- 分位数使用 NumPy `percentile` 的 `method="inverted_cdf"`，结果必须是真实观测值，不允许线性插值。同一输入一次加载和按指标/窗口单遍消费必须得到完全一致的结果。
- HM 仅使用大于零的有效逐请求吞吐样本。无合格样本时值为 unavailable，不以零冒充。
- TPOT Token-WM 的权重是每个请求的 decode token 数 `completion_tokens - 1`，定义为 `sum(tpot_i * decode_tokens_i) / sum(decode_tokens_i)`。仅纳入 TPOT 有效且权重为正的请求。
- Decode throughput Token-WM 独立对逐请求 decode throughput 使用同一 decode-token 权重加权。该值、Decode HM 和 Trial 聚合 output token throughput 是三个不同指标。
- Metric Catalog 使用规范 metric/statistic 对。持久化 statistic 名固定为 `value`、`n`、`eligible_n`、`am`、`std`、`tm`、`hm`、`twm`、`p1`、`p5`、`p10`、`p50`、`p90`、`p95`、`p99`、`min`、`max` 中的适用子集，不接受 `mean`、`median`、`trimmed_mean_10pct` 等旧 alias。
- 无样本或统计不可定义时，metric point 保存 `value=NULL`、`availability=unavailable`、reason 及 valid/expected/missing sample counts；显示层显示缺失态而不删除该统计行。
- 窗口矩阵覆盖请求和 Session 延迟分布、Prefill/Decode throughput、token 数与负载吞吐、cache 可观测性与命中率、Logical Request 终态、Attempt/retry、Session 终态、goodput 和实测并发。
- Console 固定集中为 Load Overview、Latency & Throughput Statistics、Request, Session, Cache & Concurrency 三类表。可选指标只在有数据时显示，但同一 metric point 不在多个零散区块重复打印。
- Trial HTML 使用 `Metric × Statistic × Window` 矩阵，支持指标分组、折叠和文本筛选。宽表使用自身滚动容器，不导致页面级横向溢出。
- Run Comparison 默认输出所有 metric points，不保留 CLI metric 选择参数。第一个 Run 是 baseline，只对同 workload、scope、window、metric 和 statistic 且 baseline 非零的数值计算相对变化百分比。
- Run Comparison 将 `sweep-point` scope 标识为 Point Summary / Sweep Point robust evidence，将 `trial` scope 标识为 Trial Statistics。Point Summary 继续保留 repetition-v2 的 median、mean、MAD、CV、Min/Max、10% trimmed mean 和 bootstrap median CI；这些是跨 Trial 二阶统计，不是 Trial statistic alias。
- Trial CSV 是统计长表，每行包含 Trial、window bounds/duration、metric、statistic、value、unit、availability 和 unavailable reason。`requests-csv` 是独立导出器，专门输出 Logical Request/Attempt 明细。
- Trial XLSX 将统计、请求明细和 metadata 放入独立 sheets。Run Comparison CSV/XLSX 使用包含 baseline Run 和 percent change 的统计长表。

## Testing Decisions

- 最高层主验收 seam 是从 Persisted Run Facts 进行 Trial Result Projection，再通过报表查询/导出服务产生 Console、HTML、CSV 和 XLSX。测试验证外部可见的 metric/statistic/window 契约、availability、窗口边界和导出布局，不绑定私有 helper 或中间 SQL 查询形状。
- 唯一必要的低层 seam 是稳定的公式契约：离散分布和五窗口边界。该 seam 直接与 NumPy 口径对比，因为 AM、sample std、Trimmed AM 和 `inverted_cdf` percentiles 是需要锁定的公式 API。
- 离散分布测试覆盖空样本、单样本、十样本截断边界、多分位数、样本标准差，以及 tuple 一次加载与单遍 iterable 输入结果完全一致。
- 窗口边界测试覆盖完整 measured bounds、不足 30 秒的 `last30s`、`drop_first_20pct`、有/无 steady 以及 `steady_core` 首尾各 10% 的精确纳秒边界。
- Result Projection 测试使用 SQLite Persisted Run Facts 验证请求必须完整落入窗口，并发积分必须按窗口裁剪，且五窗口的 metric points 具有正确 formula identity、unit 和 availability。
- 加权均值测试分别锁定 TPOT Token-WM 和 Decode throughput Token-WM 的权重、分母、正权重过滤与无有效样本行为，并明确断言它们不等于 Trial output token throughput。
- Metric Catalog 和 criteria 测试验证每个 metric 支持的规范 statistic 集、单位、未知名拒绝、旧 alias 拒绝和 SLO/stop 对 Result Projection 数值的使用。
- metric point 持久化/加载测试验证 schema v7、formula v6、`trial_windows`、规范统计名、NULL unavailable 点以及 Trial Summary 的类型化派生入口；报告不从 Python 内存结果列表重算分位数。
- Console 验收测试验证三张统一表、所有窗口列、HM/TWM 显示、样本数、unavailable 状态和可选行的隐藏，不依赖 Rich 的内部 render tree。
- Trial HTML 验收测试验证全部 metric points、分组、折叠、筛选和 unavailable 文本。视觉 QA 在桌面和移动视口检查 body 无横向溢出、区块无重叠、宽表仅在自身容器滚动，以及文本筛选只保留匹配行。
- CSV/XLSX 验收测试验证统计长表列、窗口 metadata、稳定行顺序、请求明细独立导出、XLSX sheet 分层和大明细的有界分页。
- Run Comparison 测试验证第一 Run baseline、同类统计对齐、零/缺失 baseline 不计算 percent change、Point Summary/Trial Statistics 分层、完整指标覆盖和大型比较的有界事实封套。
- 测试优先复用现有 Trial projection、fact ingestion、result store、console report、report export、result projection artifact、Metric Catalog 和 repetition evidence 测试。只为 NumPy 统计和窗口边界增加专门公式 seam。
- 好测试应断言用户可见的数学口径、持久化契约、导出格式和可用性语义，不断言私有函数调用次数、查询字符串或临时容器实现。

## Out of Scope

- 历史 schema 或 formula 的 migration、adapter、兼容读取、报表 alias 或自动重投影 CLI。
- 窗口数量、窗口名称、last-N 时长、drop 比例或 steady-core 裁剪比例的用户配置层。
- 稀疏窗口向 overall、steady 或其他窗口回退，以及用零替代不可定义统计。
- 线性分位数插值、winsorized mean、单边截断、可配置截断比例或额外的预防性统计抽象。
- 将 TPOT Token-WM、Decode throughput Token-WM 或 Decode HM 合并为 Trial 总 output throughput。
- 更改 Load Execution、admission、Logical Request/Attempt 终态、Session 执行或 Persisted Run Facts 的采集语义。
- 在统计 CSV 中混入 Attempt/request 明细，或保留过时的默认请求明细 CSV 布局。
- 让用户通过 CLI 仅选择部分 Comparison metrics；Run Comparison 始终报告完整 metric points。
- 为报告增加时序图、交互式 dashboard、远程分析服务或新的可配置图表层。
- 修改 repetition-v2 Point Summary 的 robust statistics 公式；本规范只要求它与 Trial Statistics 正确分层。
- 解决本地 Docker/Ollama E2E 环境可用性。

## Further Notes

- 本规范使用 `CONTEXT.md` 中的 Trial、Sweep Point、Persisted Run Facts、Result Processing、Result Projection、Online Observation、Post-process Execution、Metric Catalog 和 Metric Criterion 术语。
- ADR-0003 是 schema v7、formula v6、`trial_windows`、公式替换和无 migration/fallback 策略的权威决策，实现和报告不得绕过它。
- `CONTEXT.md` 的 Metric Catalog 段落仍描述 formula v6 之前的部分 statistic 集和 `mean`/`median` 口径，与当前 Metric Catalog、ADR-0003 和本规范不一致。该领域文档应另行同步，不应为保留旧口径而增加运行时兼容层。
- 本对话中的实现已通过非 Docker E2E 回归、静态检查以及桌面/移动报表视觉 QA。规范仍按 issue tracker 约定标记 `ready-for-agent`，作为审查、验收和后续维护的完整契约。
- Docker E2E 需要可用的 Docker daemon/Ollama；当前本机无法连接 Docker daemon，这是验证环境限制，不改变统计契约。
