# Workbench 界面改进与验证

后续验收：本报告当时未启动的 8 项浏览器测试已接入可复现数据，并在两轮独立生成的数据上全部通过。见[浏览器回归运行方式与验证记录](workbench-browser-tests.md)。下文保留本报告原轮次的测试状态。

日期：2026-10-18。依据[界面审查报告](workbench-taste-audit-2026-10-18.md)实施加载状态、分析位置恢复、常用操作尺寸和手机布局改进。保留现有暗色风格、轮次配色与动画实现，没有新增依赖。本文记录该阶段提交前的验证结果。

## 完成的改进

| 范围 | 当前行为 |
| --- | --- |
| 首次加载 | 显示读取状态；Run、轮次或指标尚未返回时，不再显示成“不可用”或“尚未保存轮次结果”。 |
| 失败与空结果 | 初次失败显示错误；只有查询成功返回空集合，才显示真实空结果。后台刷新保留已读结果，并明确提示正在刷新或更新失败。 |
| 加载期间的操作 | 主舞台和完整结果页保留导航。可以在数据返回前选择视图和指标分组，选择在加载完成后继续生效。 |
| 分析位置恢复 | `result_view` 与 `metric_group` 保存到 URL，支持刷新、浏览器前后退与直接打开链接；保留原有轮次、统计窗口和时间筛选。缺省或非法值使用图表总览、时间与延迟分组。 |
| 请求参数 | 展示参数不进入结果查询。测试信息中的 evidence/stages 不携带筛选，groups 只传递其支持的 trial。 |
| 字号与操作区域 | 常用导航、按钮、筛选提高到 12–13px；手机常用控件高 40–44px，保持图表与数值的信息密度。 |
| 手机布局 | 精简重复装饰、归拢任务摘要与操作、把筛选标签和下拉框放在同组，增大控件后主图仍比原来更早出现。 |
| 监控摘要 | 仅在推理服务、GPU、工具自身三组均明确未配置、无系列且查询无错误时使用紧凑区；保留三组状态和各自入口。缺失、失败、过期、有样本和混合状态继续分别展示。 |
| 表格与键盘 | 矩阵横滚时固定统计值首列。主舞台支持方向键、Home/End、单一 Tab 焦点和面板关联。 |

## 浏览器实测

使用同一已保存任务 `run-b2f02f75b0e9`，正常读取本机 8091 结果服务。分别检查 1440×900、768×1024、390×844；三种宽度均无整页横向溢出、正常页面加载无控制台错误，七张截图均已复核。

| 手机项目 | 审查时 | 改进后 |
| --- | --- | --- |
| 导航字号 / 点击区域 | 10px / 60×23.5px | 12px / 68×40px |
| 刷新字号 / 点击区域 | 10px / 34×25px | 12px / 42×40px |
| 主图卡顶部位置 | 427.953px | 389.188px，提前约 39px |
| 矩阵行名 | 原样式未固定（源码审查） | 横滚 128px 后，Mean 左边界仍为 19px |

Top 5 的五行均能完整显示：桌面/平板内容区为 166px，手机为 206px，实际内容高度与容器高度相同，第五行底边仍有 1px 余量。三组未配置监控保留独立状态与展开链接。矩阵说明仍可打开，原始秒值、毫秒展示及单位说明均保留。

另外在应用内浏览器实际操作了“指标统计 → Token 数量 → 刷新”，确认分组恢复；左右方向键切换主舞台时，选中状态、面板和焦点同步更新。

## 自动验证

| 检查 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| `uv run pytest` | 1905 通过，47 个依赖显式环境或开关的用例跳过；无 warning |
| `npm run build` | 类型检查与正式构建通过 |
| `npm run format:check` | 通过 |
| `npm test -- --maxWorkers=1` | 14 个文件、161 项测试全部通过；无 warning |
| `git diff --check` | 通过 |

新增 17 项回归测试，覆盖分段加载、初次失败、真实空结果、刷新失败保留旧值及恢复、URL 深链/历史/重挂载、非法参数、加载期间导航、键盘行为、展示参数隔离和紧凑监控的边界。

验证中发现并修正了两处问题：测试信息请求曾携带新增展示参数；初次加载判断曾隐藏整个导航。对应回归均先确认失败再修复，恢复了加载期间可操作的导航，既有诊断测试保持不变。

仓库原有 Playwright 选择集未能启动：其测试服务依赖的 `/tmp/perf-query-optimization-20261012/frozen-inventory.json` 已不存在。未重建这份历史基线，未修改测试配置，也不将原计划的八项用例记为通过。当前页面的专项浏览器验证使用现有结果服务，独立记录正常读取与故障注入情形。

专项浏览器验证的五组状态序列全部通过：延迟初载且提前选择分组、刷新恢复 Token 分组、后台 metrics 503 保留旧结果并在恢复后刷新成功、初次 trials 503 显示错误、成功空响应分别在矩阵和图表视图显示正确空状态。延迟、503 和空响应仅在独立浏览器拦截层注入，没有修改服务或保存数据。九张最终截图均已复核，无 JavaScript 运行错误。

正常读取、页面刷新、注入 503、恢复刷新四个阶段，120 个矩阵 DOM 单元格的文本及标签集合哈希一致。验证脚本初期的三次选择器、渲染等待及空状态视图判断问题已修正，原始失败记录保留在专项证据目录中；这些脚本失败不属于产品回归结论。

## 测量准确性与动画边界

本轮生产改动限于前端展示、导航和样式；没有修改请求执行、计时、调度、指标公式、存储或结果读取后端。对同一保存任务，构建前后 API 响应经 JSON 序列化后的 SHA-256 完全一致：

| 数据 | 数量 | SHA-256 |
| --- | --- | --- |
| Trials | 2 | `78a0227cb48106fe414534e8cb30946915524d4d02751c99e7a4aa6b70d72899` |
| `metrics?window=overall` | 610 | `693790eb03dac14e8d4d4b62e47cd91e97c96e2d296b2180c095d586c35aed9e` |

`RunScene.tsx`、`ScenePlayback.tsx`、`SceneCharts.tsx`、`scene-playback.css`、`run-scene.css` 的本轮前后文件哈希一致，原有动画相关测试随前端全套通过。之前尚未提交的动画 CPU 优化保持原样。

本轮没有重新进行真实推理负载或 CPU 对照实验，不据此宣称浏览器零开销。既有测量边界见[动画 CPU 验证记录](workbench-animation-cpu-validation-2026-10-18.md)。当前数据一致性核对的范围是上述同一保存任务，不代替新的性能实验。

## 文件与本机证据

实现：[Run.tsx](../frontend/src/pages/Run.tsx)、[DeskDiagnostics.tsx](../frontend/src/DeskDiagnostics.tsx) 及相应样式。回归：[run-results-state.test.tsx](../frontend/tests/run-results-state.test.tsx)、[desk-diagnostics.test.tsx](../frontend/tests/desk-diagnostics.test.tsx)。

本机证据不加入 Git：

- [桌面截图](/tmp/perf-workbench-ui-validation-20261018/visual/1440-fold.jpg)、[手机截图](/tmp/perf-workbench-ui-validation-20261018/visual/390-fold.jpg)、[手机完整页面](/tmp/perf-workbench-ui-validation-20261018/visual/390-page.jpg)、[矩阵横滚](/tmp/perf-workbench-ui-validation-20261018/visual/390-matrix.jpg)。
- [布局测量](/tmp/perf-workbench-ui-validation-20261018/visual/css-verification.json)、[视觉验收说明](/tmp/perf-workbench-ui-validation-20261018/visual/README.md)。
- [后端测试日志](/tmp/perf-workbench-ui-validation-20261018/pytest.log)、[前端测试日志](/tmp/perf-workbench-ui-validation-20261018/frontend.log)、[旧浏览器测试启动失败日志](/tmp/perf-workbench-ui-validation-20261018/browser.log)。
- [专项浏览器验收说明](/tmp/perf-workbench-ui-validation-20261018/browser-current/README.md)、[五组状态序列与截图索引](/tmp/perf-workbench-ui-validation-20261018/browser-current/state-validation.json)。

上述 `/tmp` 证据受本机临时目录生命周期约束。工作区原有的 AGENTS.md、动画与测试修改、其他未提交报告和本地验证文件均保留。
