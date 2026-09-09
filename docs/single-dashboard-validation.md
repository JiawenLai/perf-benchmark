# 单页 Run 仪表盘验证（2026-09-08）

## 实现范围

2026-09-08 版本曾按正式结果、模型服务、GPU 和压测客户端四个模块组织；2026-09-09 的五来源分区和完整表格见文末补充。原四模块版本共用时间范围和 crosshair。请求、Attempt、Trace、日志和 Nsight 入口放在本页下方折叠区。服务模块包含 PD/KV transfer、speculation、HiCache 和 LMCache；没有采集到的数据保持不可用。客户端输出事件相关估算明确标为 estimate/proxy，不能用作真实 speculative acceptance。

正式趋势由 Standard Metrics 从测量事实生成固定 10 秒桶，经既有 Metrics/Saver 可靠通道提交 SQLite，再由 ResultReader 查询；请求统计归请求开始桶，token workload 归完成桶。桶分母、迟到更新、ITL 样本和服务 histogram 的差别见 [运行观测](run-observation.md)。schema 10 / standard-window-v7 直接拒绝旧数据库，没有 migration。

## 自动验证

- `uv lock --check` 通过。
- `uv run pytest`：838 passed、13 skipped，371.09 秒，无 warning。最终输出为本机 `/tmp/dashboard-verified-tests.log`；此前失败记录不作为通过证据。
- 核心规模 8,997 行，低于 9,000 行硬门槛。
- 本机 Grafana 的 90 个有查询面板均无查询错误，其中 58 个返回非空数据帧。结果保存于 `results/single-dashboard-20260908/query-validation.json`。Tempo 使用 Grafana 原生 `/api/search` proxy，其他数据源使用 `/api/ds/query`。空结果只证明查询可执行，不证明已采集真实数据。

## 原生浏览器验证

在本机 Grafana 检查了 1280 像素视口双列布局、mean/p99/min 选择和拖动图表框选。框选后的全页范围为 19:09:04.401–19:09:37.313，请求列表包含与范围相交的请求。点击 Turn 后仍在 `perf-run` 页面，保留 from/to、Trial、筛选和 am/p99/min，并更新 selected_turn。

基础 fixture 包含两个 Trial 的完成 Run 与取消 Run。另一个 fixture 通过真实 Go HTTP Executor 请求 mock SSE 服务，并由本机 Alloy/Prometheus 抓取两个 rank 的模拟 histogram，验证服务查询链。可预览 Run `run-2159fab509f1`（19:56:21–19:57:25 Asia/Shanghai）。短 Run 只有一次有效 scrape，无法计算 histogram rate；延长到约 64 秒后，在原生页面确认 TTFT/E2E 的 mean/p99 曲线出现，并保持 rank 0/1 分离。这些数据均明确标记 MOCK。

## 开销与验证边界

独立组件测量使用 10,000 条合成 Turn/ITL 记录、100 个消费批次。关闭周期发布的三次用时为 0.4017/0.1697/0.1579 秒，启用为 0.3703/0.3204/0.3238 秒；单次发布最大约 29.44 ms。原始结果为 `results/single-dashboard-20260908/timeline-cost.json`。

这次组件测量在全量测试结束后单独运行，但没有交替顺序或充分预热，也没有 SQLite writer、实际网络负载和客户端尾延迟，因此仅记录成本量级，不能用中位数差声称性能验收通过。没有重新启动用户已停止的性能瓶颈调查。

本次没有真实 vLLM/SGLang 模型服务与 GPU 的端到端验收，没有证明 C1000 或 Observation 非干扰门槛通过。服务端 Trace、真实 speculative acceptance、缓存命中和 Nsight kernel 的因果对应仍依赖真实采集证据。


## 2026-09-09：五来源分区与完整统计表

正式 Run 页面按测试结果、推理服务、GPU 与互联、Nsight 分析、压测客户端组织。各来源的补充内容在所属分区内折叠；采集状态位于页面前部，未配置、无样本与失败不被空图掩盖。曲线默认 mean / p90，输入/输出/总 token 吞吐合并，PCIe、NVLink 收发和 SM/HBM 活跃度各按同单位合并；请求 Prefill/Decode throughput 分图。

完整分布表仅保留 AM 均值；其他均值放入独立表，默认三项，可查看全部指标。五窗口对比、标量、请求分组和重复测试均读取 SQLite 已保存的结果。表格不随曲线框选重新计算。一个 Trial 被明确选中时省略重复的 Trial 列；宽表可横向滚动，单元格使用6位有效数字，原值保留在 `/metrics` 查询中。

验证：

- `uv lock --check` 通过。
- `uv run pytest`：855 passed、13 skipped，402.88 秒，无 warning；日志 `/tmp/analysis-dashboard-verified-full.log`。最后的 Run 计数显示调整后，统计/结果服务/时间线定向测试再次通过：20 passed，4.77 秒，日志 `/tmp/analysis-dashboard-last-focused.log`。
- 新增应用层投影文件按精确路径分类，核心仍为 9,000 行；没有移动公共能力或调整门槛。首次全量运行因该文件尚未分类失败，不作为通过证据。
- 真实 Grafana datasource 查询：93 个查询面板，无查询错误；42 个返回非空帧。记录 `results/single-dashboard-20260908/analysis-query-validation.json`。
- 五窗口 × 八种表视图的40次查询全部通过；单个 Trial 的分布表17行、均值主表3行、完整均值17行、标量59行、窗口对比76行。记录 `results/single-dashboard-20260908/analysis-20260909/table-query-validation.json`。
- 原生浏览器确认 AM/TM/HM/TWM 四列及 TPOT 的 HM“不适用”；切换 Overall/Strip 时只使用各自已保存的结果，Strip 没有有效样本时保留 `no_samples`。

本次重新使用真实 Go HTTP Executor 请求本地 mock SSE 服务生成测试结果，完成 Run 为 `run-8ae839d8f9f5`，两个 Trial；另有 Trace 开启的取消 Run `run-7c899565fd61`。重复统计的非空值、后缀拆分与 CV 单位由真实 SQLite/HTTP 行为测试覆盖；上述完成 mock Run 没有配置重复次数，因此其重复表为空。

这不是实际模型/GPU 性能验收。真实 OpenAI-compatible 服务、真实数据集性能与显式 Observation stack 测试仍按各自前置条件跳过。本次只改展示与只读查询，没有重跑性能瓶颈调查。

## Business 表格与全量类型检查（2026-09-09）

- 表旁筛选采用 Business Variable 4.1.0；Business Table 3.6.1 提供六个统计标签和表内分页。请求与 Attempt 使用 Query 分页，汇总表使用 Client 分页。Grafana 仍为 11.6.11，Infinity 为 4.0.0。
- 原生浏览器确认请求 offset 从 0→50→100 时只加载对应页；普通看板翻页保持原滚动位置。筛选状态变更将 offset 50→0，隐藏 offset 使用首选项固定为 0 的 Custom 变量，避免 Textbox 首选项随当前页变化而无法复位。
- 原生浏览器确认六个标签、Overall→Last 30s、核心→全部均值指标、汇总表本地下一页。600 px 宽度可完整显示均值 AM/TM/HM/TWM，TPOT 的 HM 显示不适用；重复测试在未配置重复的 mock Run 中为空。
- 取消/重试 mock Run 的所选 Turn，Attempt 每页 1 条时第一条为 failed、第二条为 succeeded；offset 0→1 保留 request_offset=50。更改 Attempt 页大小为 10 会将 attempt_offset 复位为 0，同时显示两次事实；请求列表分页保持不变。
- HTTP 行为测试覆盖过滤后总数、空页真实总数、末页、独立 Attempt 分页、页大小 1…1000 与越界拒绝。部署契约测试覆盖局部变量作用域、两种分页方式和镜像上下文包含所有正式看板。
- 全量 `uv run pyrefly check --min-severity warn`：0 diagnostics；修复可空值收窄、窄接口类型、完整测试记录和替身签名，未屏蔽诊断。
- 全量 `uv run pytest`：856 passed、13 skipped，515.71 秒，无 warning（`/tmp/business-full-pytest2.log`）。首次运行暴露 SSH 测试服务过早关闭 transport 的竞争：客户端 stdin EOF 并不代表 stdout 已读完，测试现等待客户端结束后再关闭。修复后定向 10 项和全量均通过。
- 最后的隐藏 offset 配置断言与核心检查：20 passed；`uv lock --check`、`git diff --check` 通过。核心最终 8,997 行；用户将硬门槛调整为 10,000 行，8,500 行预警与职责分类不变。
- 镜像 `perf-observation:business-panels` 构建成功，镜像内包含全部看板和三项固定版本插件。修复 `.dockerignore` 中旧文件名导致新看板无法复制的问题。最终 overview.json 与镜像内文件 SHA-256 一致：`710204f11f188d64371bce1a956553515c2adddc5b6aa8ab3c66faeb985bb196`。

上述是本地真实 Grafana/SQLite/HTTP 与 mock 模型请求的功能验证，不作为真实模型、GPU 或新一轮性能对照验收。

## 最终表格准确性与趋势判读（2026-09-09）

完整性现在以已提交的 Run 状态判定：运行中为 `in_progress`，成功收尾为 `final`，失败或取消为 `partial`。不会根据单个 Trial 的终态提前判定最终完成。收尾过程中尚未提交的窗口显示未记录；不取 Overall 替代，不填零。统计矩阵取消此前的6位有效数字舍入，使用可以还原 SQLite 原值的文本；宽列在窄屏下可横向滚动。

从现有 mock Run `run-8ae839d8f9f5` 的两个 Trial 读取五个正式窗口，逐格对比 HTTP 统计矩阵和只读 SQLite `metric_points`：2,456 个数值单元格完全一致，1,024 个不可用或不适用单元格保留原语义。核对覆盖 distribution_full、means_all、scalar，HTTP 请求故意传入无关的 `from=1&to=2`，确认正式结果没有随图表范围重新计算。

同一 Run 的首个 TTFT 桶为北京时间 `[12:51:35.713, 12:51:45.713)`，有效/预期样本均为16，持久化均值为 `0.12237669787500002 s`。从这16个成功 Turn 的 `first_output_ns - started_ns` 独立计算均值为 `0.122376697875 s`，误差小于 `1e-15 s`。桶内请求以最终 Attempt 开始时间选择；ITL 的 N 则是输出事件间隔数，不是请求数。

原生 Grafana 验证成功 Run 显示「最终结果」，取消 Run `run-7c899565fd61` 显示「保留结果」及不能作为完整测试结论的说明。趋势桶明细显示起止时间、原始值、样本数、单位、来源、公式版本与可用性。TTFT 曲线数据链接可以进入该明细；链接保留 Trial、图表时段、多选统计量、Last30s 和 request_offset=50。多指标图按指标名称提供独立链接。变量使用 Grafana 的 [queryparam 格式](https://grafana.com/docs/grafana/latest/visualizations/dashboards/variables/variable-syntax/#query-parameters) 保留多选值。

SQLite/HTTP 行为测试覆盖 Trial 已结束但 Run 尚未收尾、失败/取消保留值、完整精度、窗口未记录、迟到回填更新值和样本数但保持桶边界、成功收尾后最终状态。定向测试30项通过；最终全量 `uv run pytest` 为859 passed、13 skipped，397.53秒，无 Python warning（`/tmp/result-accuracy-full-final.log`）。Pyrefly 为0 diagnostics，lock 和 diff 检查通过。镜像 `perf-observation:result-accuracy` 构建成功，镜像与仓库 overview.json 的 SHA-256 一致：`78e32c3ea9ec16d55960cdce73cea00b94d410087dfb9d7ceeb7209c1da0a734`。

这次只改应用层读取、展示和验证，没有修改请求计时、Metrics 公式、窗口、单位或持久化测量事实。以上为本地功能与数据一致性验证，不是新增真实模型/GPU 性能验收。
