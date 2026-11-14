# 监控展示与 Grafana 验证记录

范围为工作台运行监控默认值、曲线设置和 Grafana 技术观测看板。本次从原工作区迁移相关改动到当前主分支，保留上游的共享 GPU、direct 采集、GPU 显存 MiB 显示和已移除 Nsight 入口等行为。质量 worker 清理已在上游，不属于本次改动。

以下记录区分 2026-11-13 至 14 日原工作区的历史验收与本次候选验证。原始日志、fixture、部署 override 和截图保存在原工作区的本地证据目录，不纳入 Git；文中的本地路径不是仓库下载链接。

## 交付行为与口径

| 视图 | 默认行为 | 数据边界 |
| --- | --- | --- |
| 工作台压测现场 | TTFT、TPOT、E2E、ITL、每请求输入/输出 token；mean/P90；桌面两行三列，窄屏分页 | ResultReader 已提交的 10 秒桶；已有偏好继续保留，URL 临时选择优先 |
| 曲线设置 | 指标、统计、图表类别及布局可调；预览真实选择，草稿保存后生效 | 仅当前浏览器；运行监控与测试结果独立；推荐配置仍需保存 |
| Grafana 客户端趋势 | 20 项现有趋势，默认 `am,p50,p90,p95,p99,min,max,hm` | HM 仅用于有持久化点的请求吞吐；标量保持原义，不制造 std/TM 等趋势 |
| Grafana 服务诊断 | 独立的 `am,p1,p5,p10,p50,p90,p95,p99` 选择器 | Histogram 桶估算；保留实例、模型和 engine/rank，不平均实例分位数 |
| Grafana 正式窗口 | 完整分布列、全部均值指标及无白名单的指标目录 | 来源为正式持久化窗口；不随框选范围重算，不平均桶 P90 |
| 多实例与 GPU | 实例、GPU 来源与编号支持 All 或多选；GPU 身份为 `(instance, gpu)` | 同编号跨来源不合并；MIG 被排除，不推断 engine 到 GPU 的映射 |

输入/输出 token 为服务端 usage 的每请求用量，不是 token/s；缺失保留不可用原因。ITL 是已观测输出事件间隔，事件数不等于请求数或 token 数。运行中曲线只含已完成并提交的请求，晚完成可回填开始桶；失败、取消和无样本不补零。当前 Standard 目录包含 92 指标、331 个指标/统计组合，timeline 为 20 指标、82 个组合；动态目录按实际已提交行返回，不把这些计数作为白名单。

`/series` 上限为每次 80,000 个所选统计点，超限明确拒绝，要求缩短范围、减少统计项或选择单 Trial。此改动不改变请求计时、指标公式或正式窗口。

## 原工作区的历史验证

这些结果对应当时的源工作区及部署模板，不能代替本次合并候选的回归。

| 验证层 | 已记录结果 | 能证明的范围 |
| --- | --- | --- |
| 前端单元测试与构建 | 40 文件、434 项通过；最后文案变更后 5 文件、50 项定向通过；TypeScript/生产构建通过 | 当时工作台实现与设置逻辑 |
| 工作台浏览器 | 最终 9 项通过，覆盖 1440/768/390px；设置交互在 1440/390px 各 15 项通过 | synthetic `edges-64` 经真实 Results HTTP/ResultReader 的交互、分页、偏好隔离和布局；不证明真实模型性能 |
| 原工作区最终 Python 回归 | `uv lock --check` 通过；`uv run pytest`：3634 passed、51 skipped、2 deselected，672.79 秒，退出 0，无 Python warning | 含该工作区其他改动的历史全量结果，不能归为本次候选结果 |
| 受控 PromQL | promtool 3.2.1：40 case、11 项显示/变量/链接检查通过 | 固定样本、身份保留、筛选及负向哨兵；不证明真实 exporter 兼容 |
| 实际历史 Run 展示 | 原部署最终 dashboard v8：20 项趋势与 7 个结果表查询通过 Results API/Grafana 对照 | 实际归档读取、Infinity 查询与历史展示；未重新发压 |
| 隔离 mock，多源采集与展示 | Grafana 11.6.11 和 12.4.14 各 62 API case、7 浏览器交互通过，页面异常均为 0 | mock exporter → 实际 Prometheus → 实际 Grafana 的采集、查询和筛选；同组逻辑用例跨两个版本执行 |

工作台浏览器还检查了保存/刷新、放弃草稿、推荐配置、图表隐藏与恢复、键盘展开、窄屏保存区、工具栏边界、无横向溢出与无服务端写入。完整旧比较流程依赖 `varied-100000` frozen 结果，轻量 fixture 未覆盖其修改后的完整流程。视觉检查保留了设置页 12px 次级说明占比和内容底边不齐两项 WARN；必要缩写 `UTC`/`N/A` 的 lint 误报亦保留，没有声称所有视觉 lint 为零。

历史原始失败与后续成功分别留档。最终 Python 跳过项包括需显式启用的真实数据、真实服务、full 栈和性能门槛，不能将跳过记为通过。

## 实际历史部署的证据边界

采用 2026-11-03 的 `run-4d42f0816211`，共 22 个成功 Turn，通过匹配的历史 v14 ArchiveReader 读取；没有改写旧结果或引入迁移。技术看板初次验收为 v7，变量插值修复后原部署更新为 v8，六个组件 RUNNING 且容器健康检查通过。

- 六项关键趋势：Reader → Results HTTP → Infinity 的 252 个桶点一致，其中 210 可用、42 为 `no_samples` 空值。
- 全部 20 项趋势：HTTP → Grafana 的 480 个桶点一致，保留 `no_samples`、`bucket_in_progress`、`insufficient_arrivals`。该历史 Run 没有吞吐 HM 时序，不补造。
- 七个正式表查询：分布 18 行、完整均值 18 行、标量 74 行、窗口比较 92 行、指标目录 331 行；分组与重复实验为 0 行，只验证了空响应链路。
- 新浏览器会话显示默认统计、关键指标与负载图；完整分布列和稳定 Trial ID 可见。将 Grafana 时间范围缩至 1 毫秒后，完整窗口表内容不变，其请求不含 `from/to`。

这些计数来自历史部署验收；v8 修复后又复核了 20 曲线与 7 表查询。历史服务/GPU/Trace 已超过七天保留期，原 Prometheus 当时为 0 active targets，因此它们不能证明当前采集有效。原部署使用当时源模板；本次候选保留主分支已有的共享 GPU 和 `mbytes`（IEC MiB）修复，历史截图不能充当本次候选的完整部署复验。

## 多源 mock 与插值修复

固定输入覆盖同一模型的 2 服务实例 × 2 engine/rank 身份，以及 2 GPU 来源 × GPU 0/1。验证逐项比较实例、模型、engine、engine_index、worker_id、tp_rank、dp_rank；GPU 同时核对来源和编号。4 个实际 scrape targets 均 up，包含其他 Run、replay、MIG 和缺 GPU 编号的负向哨兵。

| 服务实例 / rank | 运行请求 | KV | TTFT mean / P90 |
| --- | ---: | ---: | ---: |
| `svc.a:8000` / 0 | 11 | 15% | 0.5 / 0.9 s |
| `svc.a:8000` / 1 | 12 | 35% | 1.5 / 1.9 s |
| `svc.b:8000` / 0 | 13 | 55% | 3.0 / 3.8 s |
| `svc.b:8000` / 1 | 14 | 75% | 6.0 / 7.6 s |

GPU 来源 `gpu.a:9400`、`gpu.b:9400` 的 GPU 0/1 分别为 10/20/30/40% 利用率、1024/2048/3072/4096 MiB 原值、50/60/70/80 W。62 个 API case 同时对照固定 oracle、Prometheus 查询与 Grafana frame，覆盖 All、单来源、单编号、交集和显式多选，涉及队列、KV、TTFT、GPU、PCIe 与 NVLink 等 14 类面板目标。

浏览器实际选择 `svc.a:8000` 时，原 `${instance:regex}` 只产生一层反斜杠，PromQL 双引号字符串返回 `unknown escape sequence U+002E '.'`，面板为空。修复为 Prometheus 数据源默认插值 `${instance}`、`${gpu_instance}`、`${gpu}`、`${trial}`；GPU 编号变量查询同步修改，字段筛选所需的 `${server_statistics:regex}` / `${statistics:regex}` 保留。修复前失败和修复后单选/多选成功均有留档。

同组 62 API case 与 7 浏览器交互在 Grafana 11.6.11、12.4.14 分别通过，不计为 124 个不同覆盖点。Mock 使用隔离 Prometheus 和数据卷，未向原部署注入样本。`promtool check metrics` 能解析 444 条序列，但对已有 `vllm:` 名称产生 21 条命名 lint 提示（退出 3）；实际 scrape、查询和规则用例通过，不将命名 lint 记作无告警通过。

本次没有真实推理、多机多卡、DCGM exporter 或 NVLink 硬件验收，没有长期压力或真实性能结论。TP/DP 仅覆盖 0/0、1/1；不覆盖 TP×DP 全组合、混合引擎标签形状、MIG、NPU、每链路 NVLink 或 engine-to-GPU 映射。Histogram 没有另构造跨 Run 污染哨兵，不扩大该负向覆盖。

## 本地证据位置

以下目录相对于原工作区，仅作为本地留档索引：

| 本地目录 | 主要证据 |
| --- | --- |
| `.qa-evidence/monitoring-display-2026-11-13/` | 前端测试、构建、浏览器和首次 Python 回归日志 |
| `.taste-skill/monitor-defaults-final-scene/`、`.taste-skill/monitor-defaults-final-settings/`、`.taste-skill/monitor-defaults-settings-review/` | 桌面/手机截图与设置交互结果 |
| `.qa-evidence/grafana-deployment-2026-11-13/` | 首轮 v5 部署与回滚副本、72 点和 18 行初验、失败尝试日志 |
| `.qa-evidence/grafana-technical-2026-11-13/` | v7 的 20 曲线/7 表、浏览器、40-case PromQL 与原始回归记录 |
| `.qa-evidence/grafana-mock-multisource-2026-11-14/` | 固定 fixture/oracle、62 API/7 浏览器、两版本截图、v8 部署复核、最终源工作区全量日志 |

历史部署依赖本地 `overview.deployed.json` 与 `dashboard.compose.yaml` 模板输入挂载；它们不是本次 Git 交付物，删除证据目录会影响按该 override 重建。新部署应从本次仓库模板构建并独立验证；已有数据卷应保留。

## 本次候选验证

候选最初基于 `origin/master` 的 `ccffa7a7`，只迁移本次监控/Grafana 改动，共 28 个文件。原工作区的其他功能、原始结果、部署 override 和截图不进入提交。隔离工作树的完整候选回归如下；提交前同步最新主分支的结果另列于下文：

| 验证 | 候选结果 |
| --- | --- |
| 依赖与构建 | `uv lock --check`、`npm ci`、TypeScript/生产构建通过 |
| Python 完整回归 | 独立缓存目录并启用 Observation 依赖：3950 passed、63 skipped、2 deselected，675.39 秒，退出 0，无 Python warning |
| 前端完整回归 | `npm test -- --maxWorkers=2`：41 文件、481 项通过，73.23 秒，退出 0 |
| 监控浏览器 | 5 项通过：1440/768/390px 默认六指标 mean/P90、设置保存、URL 覆盖后恢复、运行与结果偏好隔离 |
| 补充浏览器 | demo 4 项、ResultReader fixture 4 项通过：通知键盘焦点、Trial/偏好恢复、现场布局与导航、时间草稿、子路径和重复导航；均单 worker、退出 0 |
| 候选 Grafana mock | Grafana 11.6.11、12.4.14 各 62 API case、7 浏览器交互通过；4 个 scrape targets 健康，页面异常为 0 |
| 代码审查与范围 | HM-only/HM+P90 设置预览与实际曲线一致；默认统计说明已修正；无剩余阻塞发现，`git diff --check` 通过 |

Grafana 部署截取候选中服务/GPU 的 45 个面板，查询、options 和 fieldConfig 与候选完全一致；只有隔离部署标题、布局位置及无关变量被调整。最后三处客户端统计说明修正后，重新生成部署文件的 SHA-256 不变，因此上述实际运行证据仍对应该部署。完整 125 面板模板通过结构、指标覆盖和变量契约测试；客户端历史 Run 的 Infinity 查询证据仍属于前述历史验收，没有将其改称候选完整部署验证。

初次默认并行的前端完整回归为 478 passed、1 failed：RunSwitcher 等待超时；原用例独立 11 项通过，随后完整回归限制为 2 个 worker，481 项通过。没有修改该用例、超时或通过门槛。初次 Python 回归遇到 3 个 TUI ready 超时后被中断（退出 130）；3 个原用例独立通过。导入审计未发现候选文件进入 TUI 启动链，但超时根因尚未证实，不把失败直接归为环境问题。

随后首次完整 Python 回归为 2 failed、3843 passed、74 skipped、2 deselected，912.37 秒：一项诊断 span 用例缺少 `opentelemetry`，另一项全天曲线用例在封存文件存在性检查失败。前者为未修改的既有用例；通过 `uv sync --frozen --extra observation` 安装项目声明的 Observation 可选依赖后，原用例通过，不增加依赖声明或跳过测试。

封存用例及归档实现同样未修改。归档协调使用用户级 `result-sealing` 目录：任意其他 writer 活跃时，当前数据库只登记 pending，由最后关闭的 writer 执行封存；该用例则在关闭后立即断言文件存在。失败数据库随后已自动生成完整 archive，原用例单独复验为 1 passed、10.47 秒。失败时没有 lock 快照，不能指认具体外部 writer；机制与延后生成的文件支持共享协调干扰。最终完整回归使用 `XDG_CACHE_HOME=<本次证据目录>/isolated-cache uv run --extra observation pytest`，已核实该设置隔离 `perf-benchmark` 缓存和子进程归档协调目录，没有更改源码、断言或超时。

首次浏览器默认启动缺少 fixture/root 参数；首次宽范围外部 fixture 运行又出现 10 failed、5 skipped、8 passed，其中包含加载等待和未提供的 frozen 大数据结果。最终按实际 fixture 限定上述 13 项相关用例并通过，未放宽断言。Demo 启动另有 7 条延期封存契约错误，来自当前 writer 以外的待处理封存项；只读检查时共享 pending 目录已空，无法追溯具体数据库，因此不声称该运行日志无异常。所有失败、成功和诊断日志均保留。

候选证据位于隔离工作树的 `.qa-evidence/monitoring-grafana-delivery-2026-11-14/` 和 `.qa-evidence/grafana-mock-multisource-2026-11-14/`。完整 frozen 比较、百万行场景、长期压力、真实推理和真实多 GPU 仍未在本次候选验收；mock 不替代这些结论。

### 同步最新主分支后的集成验证

完整回归期间，主分支合入 PR #150，更新到 `c77060e8`。本次候选同步到该版本后仍为原定 28 个文件；唯一文件交集 `frontend/src/labels.ts` 完整保留上游 8 行与本次 4 行，其余候选产品和测试文件保持不变。独立复核确认无冲突或范围增减。

| 最新基线验证 | 结果 |
| --- | --- |
| 前端完整回归 | `npm test -- --maxWorkers=1`：42 文件、484 项通过，150.93 秒，退出 0 |
| 构建与监控浏览器 | 生产构建通过；独立 fixture 的 5 项浏览器用例通过，13.5 秒；构建和浏览器日志无 warning/error |
| Python 集成回归 | 独立缓存并启用 Observation；全部 `tests/observation`，以及工作台设计、跨 Run 比较、封存和 Reader 模块：491 passed、5 skipped，225.86 秒，退出 0，无 Python warning |

五项跳过依赖真实采集证据或 Loki/Pyroscope full 栈，不计为通过。本次在最新基线上执行上述集成回归，没有再次执行全部 Python 测试；3950 项完整回归对应同步前的 `ccffa7a7` 候选。Grafana 模板未因同步改变，已验证的两版本 mock 部署内容不变。
