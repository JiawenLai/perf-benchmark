# 工作页面流程优化实施计划

设计：`docs/superpowers/specs/2026-11-01-secondary-workflow-design.md`，用户已批准。执行方式：同一会话并行实施独立页面组，主代理整合共享样式与导航并统一验证。不提交或推送。

状态：各组实施、整合、独立复核及相应验证完成。最终结果与原始告警说明见 `docs/workbench-workflow-validation-2026-11-01.md`。

## 1. 启动与设置

所有权：`pages/Control.tsx`、`pages/Preferences.tsx`、`platform/setup-pages.css` 及独立相关测试。

- 为上传直达、URL 配置恢复、取消二次确认、跨分类及刷新草稿恢复添加行为回归，先确认当前失败。
- 改为 URL 选择状态，上传跳到场景分类，上传成功可回启动。
- 加行内取消确认及焦点恢复；设置草稿只在当前浏览器会话保留，显式保存才应用。
- 调整启动主次布局与设置保存栏，运行该组测试。

## 2. 任务与对比

所有权：`pages/Runs.tsx`、`pages/Compare.tsx`、`task-list.css`、`comparison-page.css` 及独立相关测试。

- 为搜索历史、列表返回上下文、对比禁用说明与焦点交接添加行为回归。
- 搜索连续输入 replace 历史，保留筛选 URL；任务详情链接携带 `return_to`（仅内部 `/runs` 地址）。
- 增加现有开始/对比入口和可恢复空状态。
- 按任务、轮次、规则、结论组织内容；保持全部比较验证及 payload；添加状态提示和结果定位。
- 运行该组测试。

## 3. 请求与排查

所有权：`pages/Requests.tsx`、`pages/RunDetail.tsx`、`requests.css`、`run-desk.css`、`DiagnosticFrame.tsx` 及独立相关测试。

- 为高级筛选草稿/应用/校验/清除添加行为回归；保留页外所选请求。
- 显示已应用范围，空状态可清除条件/回第一页。
- 核实仓内 Grafana 结构与可定位目标；仅使用真实能力，保留完整看板。
- 子页保留 `return_to`；根任务返回列表调用共享 `runListReturn(params)`。
- 运行该组测试。

## 4. 共享壳与结果层次

所有权：`platform/WorkbenchShell.tsx`、新 `workspace-navigation.ts`、新 `workspace-flow.css`、`pages/Run.tsx`、对应独立测试。

- `runListReturn(params)` 仅接受 `/runs` 和其查询参数，其他目标回 `/runs`。
- 壳返回入口说明目的地；页内标题不重复，保留跳到主要内容和原有路由。
- 统一辅助操作、详情页导航和筛选行层次，所有新增 CSS 限定 `.workbench-page` 并使用现有 token。
- 首页源码无改动。

## 5. 整合验收

- 基线已完成：355 前端测试通过、`uv lock --check` 通过；完整 Python 基线运行中。
- 前端类型检查、构建、测试、格式检查、完整 Python 测试、依赖锁检查与 `git diff --check`。
- 真实浏览器验证上传/配置、取消确认、设置草稿、列表返回、对比焦点/结论、筛选恢复；保留原浏览器回归。
- Hallmark `--scope app --render --kept`，桌面/小笔记本/手机截图；首页相同模拟状态复核。
- 独立代码与截图复核，修复实际问题；保存验证结果与前后对照。不宣称真实模型、GPU 或性能验收。
