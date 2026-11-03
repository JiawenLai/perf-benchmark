# Workbench UX Simplification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 减少启动、对比和资源排查中的重复选择及页面往返，让结论、证据缺口和下一步直接可见。

**Architecture:** 复用现有React页面、URL状态、上传mutation和monitor响应；将比较呈现、资源趋势及场景导入按职责提取为小组件。不改执行链和结果事实，完整能力通过渐进展开和高级入口保留。

**Tech Stack:** React19、TypeScript、TanStack Query、Tailwind4、现有CSS、D3/SVG、Vitest、现有浏览器回归。

**Spec:** docs/superpowers/specs/2026-11-03-workbench-ux-simplification-design.md

## Global Constraints

- 不改后端API、配置schema、八阶段契约、数据库schema、指标公式/窗口/精度/判定、执行或Native代码。
- 不默认允许比较条件变化，不把unknown/unavailable补0，不把未通过检查改为可比。
- 不安装新依赖；不运行新的Windows压测、模型切换或GPU采集。
- 实施与审查阶段不提交、推送或合并；完成验收后，用户已明确授权 commit、提交 PR 并合并。原有两篇验证文档及原始证据保持原样，不纳入交付范围。
- 保留Cobalt、首页、所有已有路由、返回上下文、URL状态和完整诊断入口。
- 先写有意义的失败行为测试，再最小实现；不为文案或排版编写实现镜像测试。

## Review Focus

- 异步加载与快速切任务：不能将旧任务唯一轮次写入新任务URL，失效显式轮次不能被静默覆盖。
- 部分证据不足：缺失原因和load_qualified未知不变成通过，格式化不隐藏原始值或重算后端结论。
- 原生资源范围与覆盖：末5分钟截断、不同来源GPU0、真实0、过期/无数据及scope切换保持正确。
- 启动不确定状态：单次上传/启动，旧job或非本次config不能触发导航，准备后失败和离页不误操作。
- 导航与窄屏：现有深链接、selected_turn、trial/from/to/return_to及键盘焦点连续保留。

---

### Task 1: 对比默认值、结论与数值呈现

**Files:**
- Modify: frontend/src/pages/Compare.tsx
- Modify: frontend/src/ComparisonRules.tsx, frontend/src/comparison-page.css
- Create: frontend/src/ComparisonResult.tsx（只承载比较结果呈现；如同文件足够窄可不提取）
- Test: frontend/tests/multi-run.test.tsx，必要的结果呈现行为测试

**Interfaces:**
- Consumes: existing /api/compare response conditions/metrics/load_qualified/quality/repetitions/source_content/directly_comparable; existing URL baseline/candidate/baseline_trial/candidate_trial/rules.
- Produces: Compare路由完整交互；格式化仅展示，原始response继续交给JSON/图表；不修改通用Table的其他页面行为。

- [x] 写并运行失败测试：两侧唯一轮次自动URL选择/可提交、多轮次不自动选择、无效显式轮次、快速任务切换和返回恢复。
- [x] 写并运行失败测试：不可比时具体阻塞在摘要显示，原始条件默认折叠且可展开；raw数值可查，missing/0/relative_delta=unknown正确。
- [x] 最小实现：折叠高级规则、按钮靠近选择；后端结论和指标先呈现，原始证据后置，复用metricDisplay/formatResultNumber等已有工具。
- [x] 运行multi-run和新增行为测试、typecheck、format检查；记录RED/GREEN与变更路径。交由独立审查，实施阶段不提交。

### Task 2: 原生资源分组与任务导航

**Files:**
- Modify: frontend/src/DeskDiagnostics.tsx, frontend/src/pages/RunDetail.tsx
- Modify: frontend/src/pages/Run.tsx, frontend/src/pages/Requests.tsx（仅导航接线）
- Create: frontend/src/ResourceMonitor.tsx（共享契约、sparkline及分组展示）
- Create: frontend/src/TaskNavigation.tsx（接收现有五种目的地href与active状态，三组导航）
- Modify: frontend/src/desk-diagnostics.css, frontend/src/task-detail.css
- Test: frontend/tests/desk-diagnostics.test.tsx, frontend/tests/diagnostic.test.tsx, frontend/tests/run-desk.test.tsx，相关Requests/浏览器导航测试

**Interfaces:**
- Consumes: GET /api/runs/{id}/monitor，仅传trial/from/to；现有MonitorDocument/series/points响应；现有各页面生成的目的地URL。
- Produces: ResourceMonitor按service/gpu/client组读取与绘制，不引入request-top读取；桌面原摘要复用相同渲染。TaskNavigation保留现场/结果/明细/Trace/诊断的现有href及aria当前状态。

- [x] 失败测试：分类实际过滤、无Grafana也能看原生图、truncated返回范围、来源身份与过期/0/unknown、切scope不显示旧图。
- [x] 抽取已有资源展示，默认核心趋势、其余指标/覆盖详情展开；Grafana与高级诊断仍有可达链接，显式source继续现有路径。
- [x] 失败测试并实现三组导航，所有原始链接及查询参数仍可达，Requests逻辑不变。
- [x] 运行上述关联测试、typecheck、format检查。独立审查后进入下一任务，实施阶段不提交。

### Task 3: 原位场景导入与本次启动接续

**Files:**
- Modify: frontend/src/pages/Control.tsx, frontend/src/pages/Preferences.tsx
- Create: frontend/src/ScenarioImport.tsx（提取原Scenarios上传能力；设置页目录列表仍保留）
- Modify: frontend/src/control.css, frontend/src/platform/setup-pages.css（仅工作页范围）
- Test: frontend/tests/control.test.tsx, frontend/tests/preferences-workflow.test.tsx, frontend/tests/browser/control-feedback-boundaries.spec.ts

**Interfaces:**
- Consumes: existing /api/control/upload(name/content)、configs、config preview、start、jobs；公共mutation key保持跨页面去重/可见性。
- Produces: ScenarioImport复用上传并可通过onImported(config)选择新场景，绝不自动start；Control仅跟踪本次已受理job.id，run_id出现才navigate。

- [x] 失败测试：启动页上传成功选中、错误/大小/扩展名/双击/跨页面pending；只读模式安全。
- [x] 提取共享上传，不复制mutation逻辑或增加另一后端接口，设置旧功能保留。
- [x] 失败测试：本次job准备→run_id→仅一次导航；旧job/换配置/离页/未知提交/准备失败无误导航或自动重发。
- [x] 接续准备状态、简化反馈文案、保留取消确认及partial结果；运行相关测试和typecheck/format检查，独立审查，实施阶段不提交。

### Task 4: 端到端与最终交付

**Files:**
- Modify: frontend/tests/browser/secondary-workflow.spec.ts及必要的现有浏览器回归
- Create: docs/workbench-ux-simplification-validation-2026-11-03.md

**Interfaces:**
- Consumes: Tasks1–3 integrated routes and unchanged APIs.
- Produces: 可复现验证记录、截图、通过/未验证边界和明确文件范围。

- [x] 运行前端typecheck、format:check、build、npm test；相关浏览器流程覆盖独立模拟服务，禁止触发Windows新负载。
- [x] 只读连接既有真实结果，以生产构建核对H1/C3对比、服务/GPU真实趋势，保留不可比结论，不替换历史服务。
- [x] 1440/768/390截图及键盘/焦点/返回行为复核；首页同视口保留检查。依所选技能记录自动检查实际结果，不伪造0FAIL。
- [x] uv lock --check与uv run pytest；范围核对、git diff --check、独立全量审查、更新验证文档和goal。实施验收阶段无commit/push，后续交付按用户明确授权执行。
