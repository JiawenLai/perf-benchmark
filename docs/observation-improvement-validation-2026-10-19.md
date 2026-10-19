# Observation 改进实施与验收记录

日期：2026-10-19。对应[实施方案](observation-improvement-plan-2026-10-19.md)和[Beszel 调研](beszel-assessment-2026-10-19.md)。

A/B/C 三批实现均已落地。新增信息用于诊断展示；正式请求计时、Metrics 公式、SQLite schema、ResultReader 正式结果契约保持原样。没有新增依赖、兼容层、migration、重试或结果缓存，也没有引入 TypeSafe 运行依赖。实现验收发生于提交前；后续交付以 Git 提交与 PR 记录为准。

功能验证和两类对照实验已完成。**正式压测开销验收仍为 indeterminate，不能宣布满足不退化门槛或整体性能提升。** 查询实验确认连接复用和预算修订有效，同时量化了响应体、CPU 和内存的新增成本。

## 1. 已实现的行为

| 范围 | 当前行为 |
|---|---|
| GPU 来源 | 以非空 `(instance, gpu)` 标识设备；UUID 为可选元数据。两台主机的 GPU 0 分开；同设备字段冲突不可用，不按最后一条覆盖；带 MIG 实例标签的数据不混入设备面板。 |
| GPU 字段 | utilization、memory_mib、power_watts 各自携带数值、来源时间、可用性和原因。单字段缺失不会让其他字段失效。TUI、Workbench、Grafana 同步使用来源和设备编号。 |
| CPU/RSS | benchmark、workers、benchmark_total、observer 分组；按指标记录成员覆盖和失败原因。首次 CPU 样本不填零，RSS 独立计算；空 workers 的真实零与枚举失败区分；PID 重用重建 CPU 基线。 |
| 采样导出 | 数值、采样时间、可用性和成员数量来自同一不可变批次。Prometheus scrape 只读快照，不采样；采样停滞时不会刷新来源时间。下一批不可用时不保留旧数值作为当前值。 |
| 来源时间 | CPU/RSS 使用采样开始时间；服务/DCGM 使用 Prometheus 样本时间。后者不能证明 exporter 内部缓存或硬件刚更新。时效分别为 4 秒、30 秒、15 秒。 |
| 查询边界 | 每组一次 PromQL 返回值和时间投影；每响应 4 MiB，所选末五分钟最多 60 个格点。完整标签先用于配对和身份，再截短显示标签；只为可见系列补全格点，避免高基数输入的稠密扩张。 |
| 展示 | 同指标多来源分别展示；完整时间轴、缺测断线、孤点、真实零均保留。主值不可用时为空，历史值明确显示为“上次观测”；查询失败不把缓存当当前数据。 |
| HTTP 生命周期 | Results 共享无 Cookie 的连接池，总计 12、单来源 12，操作总预算 4 秒；Observer GPU 查询单连接、3 秒预算。取消时等待子任务退出，关闭时释放连接。注释查询保留正式阶段边界，外部诊断只使用剩余预算。初始 8/4 预算因慢后端四人并发排队超时而修订。 |

## 2. 字段替换与文件范围

直接替换旧契约，不保留旧字段适配：

| 旧结构 | 新结构 |
|---|---|
| LiveSnapshot 的扁平 resources 和 resources_at | resource batch 的 sample_started_at_ms、sample_finished_at_ms、groups；各组 membership、expected_processes 和各指标 value、availability、reasons、observed_processes |
| GPU 共享 sample_at 与整设备单一数值状态 | 每字段 value、sample_at_ms、sample_time_basis、availability、reason，设备保留明确来源身份 |
| monitor 的 `{time, value}`、last_sample_ms | evaluated_at_ms、sample_at_ms、availability、reason、state；系列新增 series_id、identity、last_observation、sample_time_basis、max_age_ms、available_evaluations、evaluation_count |
| 可变 resource Gauge | 原指标名 `perf_benchmark_resource{process,metric}` 由 custom collector 导出；新增 resource_sample_unixtime、resource_available、resource_expected_processes、resource_observed_processes，均带 perf_benchmark_ 前缀 |

生产改动为：

- `perf_benchmark/app/observe.py`、`app/live_tui.py`、`integrations/observation_export.py`：采样、快照、导出及 TUI。
- 新增 `perf_benchmark/integrations/diagnostic_queries.py`；更新 `app/results/monitor.py`、`app/results/observation.py`：有界投影、完整网格、共享 HTTP 生命周期。复用既有路由挂载点，`app/results/http.py` 无需修改。
- `frontend/src/DeskDiagnostics.tsx`、`desk-diagnostics.css`、`deploy/observation/overview.json`：多来源及时间语义消费。
- 对应 Python、组件和浏览器测试；新增真实 Prometheus 验证入口及两份独立测量脚本 `benchmarks/observation_diagnostics.py`、`benchmarks/diagnostic_query_cost.py`。
- `docs/observation.md`、`docs/workbench.md` 和方案/验收文档；代码规模规则仅登记具体集成文件职责，8,500 预警与 10,500 硬门槛不变。

原有 `AGENTS.md` 与 `frontend/.vitest/` 本地内容保持保留。执行期间其他任务修改的 tokenizer、离线 corpus 及其文档/测试也保持原样，最终性能对照使用只包含本轮生产改动的隔离工作树。原始测试、数据库、日志和性能响应不纳入源码提交。

## 3. 功能验证（实现基线 b21eb4fe）

投影修正后、连接预算修订前执行全量 `uv run pytest -q -W error`：**2,114 通过、47 个现有条件跳过、1 项失败**。唯一失败为未修改的 HF/Pandas CSV 加载测试抛出 `ResourceWarning`，在严格模式中升级为 `PytestUnraisableExceptionWarning`。同一测试在未修改基线也以相同警告失败；当前版本按项目普通测试模式独立执行通过。没有忽略警告、改断言或修改 Loader，不能将严格全量描述为全绿。

最终 12/12 连接预算修订后，观察/资源/TUI/查询与代码规模专项在 `-W error` 下 **124 项全部通过**，报告为 `final-focused-pool12.xml`。此前普通全量为 2,112 通过、47 条件跳过；该结果属于投影修正之前的版本，仅保留为过程证据。`uv lock --check` 通过，锁定 81 个包，无依赖变更。47 项跳过均沿用原有外部数据、真实服务、Alloy 和显式性能开关条件，本轮没有增加跳过规则。

最终 15 个相关 Python 文件的 Ruff 检查、Grafana JSON 解析、限定本轮文件的 `git diff --check` 均通过。共享工作树的六个 Observation 生产文件与实际测量的隔离候选逐文件 SHA-256 相同。

前端 167 项单元测试通过；typecheck、build、format:check 通过。既有 8 项浏览器流程通过，新增资源监控流程修正测试触发方式后独立通过，覆盖两来源同 GPU 编号、零、缺口、旧值、请求失败、桌面/手机宽度。没有增加 skip/retry 或放宽原有断言。浏览器测试使用仓库已支持的本机 Chrome 设置。

真实 `prom/prometheus:v3.2.1` 的最终功能报告为 `/tmp/perf-observation-prometheus-20261019-09.json`，11 项检查全部通过，包括：

- 查询格点与来源样本时间不同；重复使用旧样本不会生成新采样时间。
- 采集循环停滞、HTTP exporter 仍存活时，collector 时间保持不变。
- 相同完整标签的 3 个 GPU、4 个服务指标，以及 4 组进程 × CPU/RSS，在 instant/range 查询中全部保留数值和时间投影。
- 双来源同 GPU 编号、迟到样本、字段缺失/恢复、目标掉线/恢复，以及 available=0 抑制旧数值。

独立查询/测量脚本测试 18 项已计入最终专项；包括异常时保留原始采样与失败记录、父进程退出后清理后代，以及合法 validity 配置解析。真实模型、物理 GPU、外部官方数据集和完整 Alloy 栈不在本轮验证范围。

## 4. 已发现并保留的失败证据

首次查询成本预检暴露了一个单元 fixture 没有模拟到的 PromQL 行为：`or` 默认向量匹配忽略 `__name__`。裸值分支合并时，相同标签的后续指标被第一项遮掉，时间分支却全部保留；组级 available 因此不足以证明每个字段完整。

修正后，值和时间分支都使用 `perf_benchmark_projection=<metric>:value|stamp` 标识，解析时严格移除内部标签并按完整来源配对。`timestamp()` 仍直接作用于裸 selector，随后才附加投影标签，避免把求值时间误当来源时间。没有保留旧裸值解析路径。

同一历史 TSDB 的修后预检确认：candidate 的 13 个逻辑指标（工具 6、服务 4、GPU 3）均有有效值/时间配对；baseline 旧合同为 12 项。性能脚本增加逐指标、逐进程守卫，不能再仅凭组级 available 通过预检。

需要保留的其他记录：

- 第一次全量 Python 调用被外层工具超时中断，不能视为测试通过；后续有完整 JUnit。
- 前端首次全量有两项失败；一次完整新运行 167 项全部通过。首次输出尾部不足以恢复第二项失败详情，这个证据缺口不补造。
- 首次浏览器执行缺少默认 Chromium 可执行文件，9 项未启动；改用既有本机 Chrome 配置后既有 8 项通过。新增流程首次失败来自刷新按钮滚动导致资源卡离开可见区，修正键盘触发后通过，原失败日志保留。
- CLI 初次五对实验漏配合法 validity，所有 Trial 标为 `not_applicable / validity_not_requested`；且该版本存在上述投影缺陷。`observation-diagnostics-paired-20261019-01` 的 20,000 条成功请求事实及所有测量仍保留，但不作为最终功能/性能验收。
- 首次成本实验停止并保存为 failed，未替换失败响应；后续使用新目录。测量脚本也补齐异常时原始证据落盘和父进程退出后的进程组清理，原执行脚本与修订哈希分别保存。
- 连接预算 8/4 的成本实验完成全部 24 个 case：3 秒慢后端、四个查看者时，candidate 两轮仅 49/192 组可用，baseline 为 192/192。连接池等待耗尽 4 秒总预算，不能把少发请求或少建连接当作优化；预算改为 12/12 后重新执行全部对照。此实验期间共享工作树被其他任务修改，报告也正确标记 `indeterminate_source_changed`，保留为问题证据而非最终验收。
- 调整连接预算后一次验证误选整个 Observation 测试目录，315 项测试未在调用时限内完成且出现未取得 traceback 的失败进度，不能视为通过；原输出与推定位置保留。随后准确的七文件专项 124 项在 `-W error` 下全部通过，包含进程组清理测试。

## 5. 性能验收状态

### 5.1 生产 CLI 干扰对照：indeterminate

最终 12/12 预算版本完成五组交替顺序的 baseline/candidate 配对，记录在 `observation-diagnostics-paired-20261019-03`。基线为 `b21eb4fe0d82110ac71209682b7142e99c5c379a`，候选为基于同一 HEAD、仅应用六个 Observation 生产文件的隔离工作树；两个源码快照及 native 哈希前后保持一致。两组均直接使用生产 CLI 和基础 Observer，`trace_mode=benchmark`，20 秒、100 req/s、C32、8 chunks、200 outputs/s，一个监控查看者每秒刷新。每轮使用新进程、新 SQLite 和相同 fixture；不将旧 Trace 三组实验的 off 视为关闭全部 Observation。

十轮共 20,000 条 Attempt/Turn/Session 事实全部 succeeded，CLI 退出码均为零，监控查询错误为零，所要求的逐指标及逐进程覆盖齐全。candidate 第四轮另记录一条 `PermissionError: [Errno 1] Operation not permitted`，保留在实验错误列表；现有证据指向 CLI 退出后的进程组清理，原记录没有 traceback，不能进一步确认具体 PGID 或信号调用。该轮采样过的 PID/PGID 随后均已不存在。成功请求事实只证明运行结果完整，不能替代负载有效性或性能门槛。

| 指标 | 配对变化中位数 | Bootstrap 95% 区间 | 原门槛 |
|---|---:|---:|---|
| 准入数量 / offering 窗口时长 | 0.0000% | [0.0000%, 0.0000%] | ±1% |
| 完成吞吐 | +0.0016% | [−0.0081%, +0.0087%] | 下降不超过 1% |
| TTFT P99 | +6.8165% | [−3.8988%, +89.2779%] | 增长不超过 2% |
| TPOT P99 | +0.4174% | [−0.6602%, +13.1506%] | 增长不超过 2% |
| E2E P99 | +3.7471% | [−1.2065%, +20.5616%] | 增长不超过 2% |
| 完整测量窗口 CPU | unavailable | unavailable | 增长不超过 5% |

**这些数值不能解释为改善。** 十轮中四轮 load validity 为 pass，只有第 2 对两侧均为 pass；其余六轮最大调度延迟为 10.100–52.422 ms，超过原有 10 ms 门槛。TTFT/E2E P99 中位变化已超过 +2%，三个延迟 P99 的区间也都跨过该门槛。生产 CLI 没有提供精确完整窗口的进程 CPU 与完整 loop-lag 分布，外部周期采样和 sampled gauge 只作为诊断证据；再加上保留的权限错误，最终结论仍为 `indeterminate`，不能宣布满足不退化要求。没有放宽门槛、删除异常或替换轮次。

### 5.2 查询成本实验：连接复用有效，新增诊断有成本

最终 `diagnostic-query-cost-20261019-03` 使用隔离候选、同一真实 Prometheus、与成本实验 02 完全相同的 Run 和固定五分钟历史范围，完成单人与四人查看、正常/3 秒慢响应/6 秒超时、两个交替轮次。24 个 case 共 480 个请求、1,440 个预期分组；HTTP 错误、缺组、重复组、意外组均为零，所有 case 收尾后活动查询为零，源码哈希前后相同。分位数由两轮全部原始请求合并计算，独立重算一致，没有重试或剔除异常值。

| 查看者 | 后端场景 | P95：基线 → 候选 ms | P99：基线 → 候选 ms | 可用组：基线 / 候选 |
|---:|---|---:|---:|---|
| 1 | 正常 | 219.26 → 224.41 | 263.07 → 265.16 | 48/48 / 48/48 |
| 1 | 慢 3 秒 | 3,243.22 → 3,277.39 | 3,322.43 → 3,291.08 | 48/48 / 48/48 |
| 1 | 超时 6 秒 | 4,260.63 → 4,440.66 | 4,274.98 → 4,675.90 | 0/48 / 0/48 |
| 4 | 正常 | 339.88 → 338.10 | 356.21 → 350.79 | 192/192 / 192/192 |
| 4 | 慢 3 秒 | 3,312.37 → 3,302.79 | 3,320.76 → 3,322.33 | 192/192 / 192/192 |
| 4 | 超时 6 秒 | 4,383.76 → 4,312.37 | 4,401.84 → 4,315.04 | 0/192 / 0/192 |

分母是每个发起请求的三个预期分组，整请求失败和缺组也计入。超时行的分组正确返回 `backend_unreachable`，不表示用零值伪装可用。4 秒是外部查询及操作的超时预算；端到端 HTTP 延迟还包含其余处理和调度，实测 P99 并非严格小于 4 秒。

12/12 预算消除了本实验中初始 8/4 预算的慢后端四人并发可用率回退。四人正常/慢响应时，两轮出站查询数均为 192，应用到代理的新 TCP 连接由 192 降为 24；代理到 Prometheus 的新连接两侧均为 24。单人正常/慢响应时，新应用连接为 48 → 6，查询数同为 48。超时取消后连接不能复用，不将这些行描述为连接优化。

新增来源时间、可用性、显式缺口网格和 GPU power 也增加成本：正常/慢响应的每请求响应体中位数为 **7,013 → 138,884 bytes（约 19.8 倍）**。四人正常场景，Results 应用 CPU 为 **13.41% → 14.57% 单核**，RSS 采样最大值为 **173.66 → 175.17 MiB**；Prometheus CPU 估计为 **5.60% → 7.15% 单核**。不能将连接减少描述为整体 CPU、响应量或性能下降。CPU 使用各自观察窗口，Prometheus 有 HTTP 采样边界，RSS 为采样最大值而非瞬时峰值；这些数值不替代 §5.1 的完整测量窗口门槛。

四人正常/慢响应时，候选 FD 从 7 增至 23，包含保持的 12 条后端连接和 4 条前端连接；基线为 7 → 11。两侧任务数均为 2 → 6；超时收尾的候选 FD 为 7 → 11。有限 case 内的回收检查不能证明长期无泄漏。

实验边界：工具 CPU/RSS 来源于真实生产 CLI；引擎和 GPU 是固定值 synthetic exporter，未运行真实推理或物理 GPU。各可见序列只有 51 格中的 3 格有实测样本，来源时间约跨 12 秒，属于稀疏历史；不是五分钟满覆盖或高基数集群。预检分别确认 baseline 12 项、candidate 13 项原始逻辑指标完整，可见系列为 10/11，覆盖数字只代表 preflight。所有场景通过同一个透明代理；它在正常模式不增加延迟，在慢/超时模式于真实 Prometheus 响应后增加 3/6 秒延迟，且复用上游连接。因此，本实验直接证明应用连接复用行为，不能证明直接连接 Prometheus 的建连 CPU 节省。

## 6. 本地证据位置

| 证据 | 位置 |
|---|---|
| Python 回归与调用超时记录 | `/tmp/perf-observation-validation-20261019/` |
| 真实 Prometheus 最终功能验证 | `/tmp/perf-observation-prometheus-20261019-09.json`；更早尝试保留同前缀编号 |
| 前端单元/浏览器原始记录和截图 | `frontend/.vitest/observation-2026-10-19/` |
| 首次无完整验收条件的 CLI 配对 | `~/.codex/artifacts/observation-diagnostics-paired-20261019-01/` |
| 初始连接预算的 CLI 配对 | `~/.codex/artifacts/observation-diagnostics-paired-20261019-02/report.json` 与 `verification-summary.json` |
| 最终隔离版本 CLI 配对 | `~/.codex/artifacts/observation-diagnostics-paired-20261019-03/report.json`、`verification-summary.json`、`candidate-isolation.json`，以及 `round-04-candidate/permission-error-analysis.json` |
| 发现投影缺陷的预检与成本运行 | `~/.codex/artifacts/diagnostic-query-functional-20261019-01/`、`diagnostic-query-cost-20261019-01/` |
| 同 TSDB 的逐指标修正预检 | `~/.codex/artifacts/diagnostic-query-functional-20261019-02/` |
| 初始连接预算的查询成本 | `~/.codex/artifacts/diagnostic-query-cost-20261019-02/` |
| 最终隔离版本查询成本 | `~/.codex/artifacts/diagnostic-query-cost-20261019-03/` |
| 最终查询窗口的 Prometheus 原始存储 | `~/.codex/artifacts/observation-diagnostics-paired-20261019-02/prometheus-tsdb/`，附 SHA-256 清单 |
| 保存与资源清理清单 | `~/.codex/artifacts/observation-diagnostics-cleanup-20261019.json` |

以上 SQLite、原始响应、日志和完整统计保存在本机，不加入 Git。测量脚本记录源码与原生扩展哈希、实际条件、所有失败和清理结果；不能把有限 fixture 的结果扩大为真实模型或高基数集群容量结论。

30 轮正式实验的 SQLite、原始响应、采样和日志均保留。最终成本实验使用的 paired-02 TSDB 已停止后存档，共 3 个文件、3,132,961 bytes；从本地副本通过 promtool 重放固定窗口，读出 4,386 行且 stderr 为空。**paired-01/03 的临时 Prometheus 因自动移除已删除，TSDB 未单独存档**；这项缺失不能由其他轮次替代，对应 SQLite、原始响应和日志仍保留。

实验服务、fixture、验证容器和专用 volume 已清理；清理核对覆盖 158 个采样身份，未发现残留实验进程。基线与隔离候选的两个受管工作树已归档，可通过任务附件恢复；主工作区保留本轮未提交改动及其他任务的原有改动。

## 7. 提交整合复验（主分支基线 8c34283f）

提交前获取远端主分支，其比实现基线多 13 个提交。交付使用独立工作树，将本轮文件通过三方应用整合到 `8c34283f288ab3eb3125650233a01c72cb958cc0`；其他本地 tokenizer/corpus、AGENTS、数据和日志未进入提交。原生扩展在独立环境重新构建，不沿用旧基线的二进制。

- 干净主分支复现 7 处 Plotly 类型错误。最小修正为：只对 scatter 设置 connectgaps、保留 marker symbol 的字面量类型、收窄 relayout 的完整范围字段，以及为原浏览器调用明确其属性更新类型；没有修改原测试断言或依赖版本。整合后 **172 项前端测试、typecheck、build、format:check 均通过**。
- 首次浏览器复验为 8 通过、1 失败：位于轴边界的半裁切点，手算包围盒中心未触发 tooltip。改为定位器悬停到该点的可见部分，保留同一时间戳和交互断言；重新生成 fixture 后 **9 项浏览器流程全部通过**，没有 skip/retry。
- 整合后普通全量 Python 测试为 **2,167 通过、48 条件跳过、2 失败**。一项是下述主分支已有核心规模超限；另一项暴露了本轮实验脚本对已退出进程组继续发信号的清理问题。该次完整日志和 JUnit 保留，没有将其描述为通过。
- 清理脚本现在检查进程组内实际运行的成员，忽略已退出/僵尸成员，仍对运行成员的权限错误失败；TERM/KILL 均有有界等待。新增回归测试先复现 PermissionError，再验证修复。原始“leader 已退出、后代仍在”测试及该文件 **20 项在严格警告模式下通过**；相关 Observation/TUI 专项 **107 项严格通过**。本次修正不进入请求执行或测量路径。
- 新主分支本身的核心规模为 **10,516 行**，超过既有 **10,500** 硬门槛；本轮核心增量为 **0**。干净主分支的同一测试也失败。保留原门槛和失败，不通过改分类、删空行、跳过测试或扩大本轮核心修改范围消除它；全量验证不能宣称全绿。
- 首次后台 Python 启动因临时目录先被清理而在 uv 启动阶段退出，pytest 未开始；第二次使用稳定临时目录得到上述完整全量结果。两次日志均保留。

本节整合日志位于 `~/.codex/artifacts/observation-delivery-20261019/`。前文性能数据仍只对应固定的 b21eb4fe 基线和当时源码/native 哈希，不作为新主分支的性能不退化证明。清理修正前实际执行的脚本已保存在 paired-03 的 `executed-observation_diagnostics.py`，SHA-256 与原报告相同；未重新测量或替换任何异常轮次。
