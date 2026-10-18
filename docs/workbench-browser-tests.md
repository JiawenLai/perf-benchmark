# Workbench 浏览器回归：可复现数据与运行方式

2026-10-18。面向电脑端的工作台功能回归；保留现有手机用例作为已覆盖行为的检查，不继续扩大手机适配范围。

## 运行这 8 项测试

在仓库的 Python 环境与前端依赖已安装后，从仓库根目录运行：

```sh
cd frontend
npm run test:e2e:ui
```

首次使用且尚未安装浏览器时，先运行 `npx playwright install chromium`。已有 Chromium 的环境可使用项目原有的 `PLAYWRIGHT_CHROMIUM_EXECUTABLE` 指定可执行文件。本次验证使用本机 Google Chrome。

[运行入口](../frontend/package.json)先执行 TypeScript 检查与生产构建，再由[独立浏览器配置](../frontend/playwright.ui.config.ts)选择原套件中的这 8 项测试。每次启动独立的本地服务、生成新的临时数据，退出后清理数据；不依赖历史 `/tmp` 路径、模型服务、下载的数据集或用户当前正在浏览的服务。测试截图写入各用例自己的 `testInfo.outputPath()`，不覆盖以前的验收截图。

保留原配置的 **1 个 worker、60 秒用例超时、30 秒服务启动超时、默认断言超时**。没有增加自动重试、条件跳过或降低数值门槛。

## 测试数据的来源与边界

[生成器](../benchmarks/workbench_fixture.py)复用仓库已有的确定性请求事实，经真实的 `StandardMetrics → MetricsRuntime → SaverRuntime → SQLiteSaver` 生成结果，再走正常的 SQLite/Parquet 同源校验封存。HTTP 与浏览器使用正式 Workbench 和 ResultReader 路径，不使用伪造的 API 响应替换正式结果。

| 属性 | 固定内容 |
|---|---|
| Run / Trial | `edges-64` / `edges-64:trial` |
| Turn / Attempt | 64 / 72 |
| Turn 终态 | 成功 48、失败 8、取消 8 |
| 重试 | 保留先失败、后成功的独立 Attempt |
| Seed | 1 |
| Run 开始 / 结束 | `2026-09-29T00:00:00+00:00` / `2026-09-29T00:00:00.212600+00:00` |
| 测试参考时钟 | `2026-09-30T00:00:00+00:00` |
| Provenance | `synthetic-browser-fixture`，保存生成器版本、固定事实与正式结果指纹 |

该数据专用于浏览器功能回归。它不是原历史冻结数据的恢复，也不是模型服务吞吐、计时准确性或百万请求性能验收证据。包含失败与取消的 Run/Trial 保留 `failed` 状态，不把这些事实改为成功。

测试参考时钟只在[测试服务](../benchmarks/workbench_server.py)显式使用 `--browser-fixture` 时生效，并在退出后恢复。七天详情保留规则仍按原公式执行；回归测试验证在真实截止边界后拒绝详情读取，没有修改 TTL、指标公式或生产时钟实现。协调文件也隔离在本次临时目录中。

[5 项数据与生命周期回归](../tests/observation/test_workbench_fixture.py)独立验证：

- 固定 Turn/Attempt 数量、状态分布、重试顺序、UTC 首点、轮次与统计窗口。
- SQLite 与封存后的正式事实一致。
- 两次全新生成的 manifest 和正式结果指纹相同。
- 七天详情截止边界仍生效，退出后恢复时钟并清理临时目录。
- 冻结模式不进入测试时钟环境；缺失或变化的冻结清单仍拒绝启动。

## 原冻结数据入口

原[浏览器配置](../frontend/playwright.config.ts)和完整套件仍保留。使用本机冻结数据时须显式提供现存目录：

```sh
cd frontend
WORKBENCH_FROZEN_ROOT=/absolute/path/to/existing-frozen-results npm run test:e2e
```

服务只校验该目录原有的 `frozen-inventory.json`，不会生成替代基线。原完整套件中还包含百万请求与外部 Grafana/Trace/控制链路检查，仍需各自前置条件；本次只报告专用入口选择的 8 项通过。`WORKBENCH_TEST_URL` 的既有外部服务入口保留，专用 `test:e2e:ui` 始终使用自己生成的数据。

## 本次修复与验收

最初启动失败来自服务硬编码依赖已不存在的 `/tmp/perf-query-optimization-20261012/frozen-inventory.json`。移除日期默认路径后，显式区分新生成的浏览器数据与原冻结数据。

实际执行原 8 项后，5 项通过、3 项失败，进一步修复了两处真实界面问题：

1. 手机 Trace/诊断页的返回入口被通用 breadcrumb 隐藏规则覆盖。将该规则限制到工作台主页面，保留详情页返回入口；对应可见性与点击断言保持不变。
2. 精确时段表单的“时段尚未应用”状态被宽泛的 `.muted` 隐藏规则覆盖。删除该规则；输入期间零请求、状态可见与应用后请求数断言保持不变。

另一项失败来自过期预期：旧用例要求刷新后回到图表页，与最新“保留指标分组”的产品行为冲突。现在选择非默认 Token 分组，等待两张对应表可见后记录全部表格文本，刷新后校验指标页、分组、全部矩阵文本及 URL 范围一致，同时继续禁止额外趋势请求。第一次重复运行暴露了新断言过早抓取旧表格的时序问题；已用对应表格的可见状态同步，没有延长超时或加入固定等待。

| 原用例 | 保留的关键门槛 |
|---|---|
| 终态工作台与详情往返 | 默认结果页；API 峰值并发 ≤4；刷新实际发出请求；Trial/Turn 保留；无新开页面或页面脚本错误 |
| 手机请求与结果 | 375×812；溢出 ≤1px；减少动画模式为 `0s` / `none`；Mean 完整可见；选择保留 |
| 现场控件布局 | 6 主卡＋1 预览；14 个指标选项；1440/1280/375px 无重叠、溢出 ≤1px |
| Trace 分页与筛选 | 两页各 6 条；存在失败记录；翻页滚动归零、不重读详情；筛选正确清除选择 |
| 结果工作区 | 12 图卡、非时间横轴；overall/last30s 与 Trial 查询边界正确；框选不重算汇总；刷新保持分组与完整矩阵 |
| 精确时段草稿 | 输入期间零 API 请求；Apply/Enter 各恰好 7 条唯一趋势请求，两个时间边界同时提交 |
| 手动刷新与比较入口 | 仅刷新当前视图所需查询；比较入口保留 Trial 与时段 |
| 子路径与重复导航 | `/tools/` 可用；Plotly 数值严格等于正式 API；10 次导航无残留图表与页面脚本错误 |

最终代码在两次独立创建的数据上均 **8/8 通过**，用时分别为 Playwright 报告的 21.5 秒、26.5 秒；两次实测 API 峰值并发均为 4。没有通过自动重试消化失败；前面的失败与修复过程保留在独立日志中。

其他验证：前端 14 个测试文件、161 项通过；后端全量 **1910 项通过、47 项按原条件跳过**，包含新增的 5 项数据与生命周期回归，用时 378.57 秒；生产构建、格式检查和 `uv lock --check` 通过。各验证日志无 warning，`git diff --check` 通过。

本次没有修改生产请求执行、计时、指标计算或结果存储实现；界面改动仅为上述两处 CSS 可见性修复。本文记录提交前的验证结果。

## 本地验证记录

- [首轮真实执行：5 通过 / 3 失败](/tmp/perf-workbench-browser-repair-20261018/browser-before-assertion-fix.log)。
- [首次重复运行暴露的断言时序问题](/tmp/perf-workbench-browser-repair-20261018/browser-fresh-repeat.log)。
- [最终第一轮：8 通过](/tmp/perf-workbench-browser-repair-20261018/browser-final-first.log)、[最终独立重复：8 通过](/tmp/perf-workbench-browser-repair-20261018/browser-final-repeat.log)。
- [前端全量回归](/tmp/perf-workbench-browser-repair-20261018/frontend.log)、[后端全量回归](/tmp/perf-workbench-browser-repair-20261018/pytest.log)、[格式检查](/tmp/perf-workbench-browser-repair-20261018/format.log)、[依赖锁检查](/tmp/perf-workbench-browser-repair-20261018/lock.log)。
- [电脑端结果图表](/tmp/perf-workbench-browser-repair-20261018/final-repeat-test-results/workbench-results-workspac-32a56-es-and-preserves-the-matrix/results-dashboard.png)、[电脑端指标矩阵](/tmp/perf-workbench-browser-repair-20261018/final-repeat-test-results/workbench-results-workspac-32a56-es-and-preserves-the-matrix/results-matrix.png)。

原始日志、截图及生成数据不加入 Git；以上 `/tmp` 证据只供本机本次验收，长期复现入口是仓库内生成器与 `test:e2e:ui` 命令。
