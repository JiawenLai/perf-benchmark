# 16 — Contract Legacy Reporting and Qualify the Feature

**What to build:** 让系统只剩下一套当前统计与报表契约，并通过完整回归、文档和视觉验收证明该契约可交付。

**Blocked by:** 15 — Complete Run Comparison Reports

**Status:** resolved

- [x] 删除旧 Trial statistic alias、重复的 Decode HM/TWM summary scalars、旧 Comparison HTML 和过时 CSV 布局。
- [x] 删除 CLI metric/statistic/lower-direction 选择参数和 steady fallback 配置/诊断字段，不保留兼容层。
- [x] schema/formula ADR、指标文档、导出文档和 `CONTEXT.md` Metric Catalog 语言与当前契约一致。
- [x] 非 Docker E2E 全量测试、静态检查和 diff whitespace 检查通过，不恢复旧分位数、fallback 或 alias 测试语义。
- [x] Trial HTML 和 Comparison HTML 在桌面、移动视口下没有 body 横向溢出、文本重叠或空白主表。
- [x] HTML 筛选、折叠和表格容器滚动通过交互验收。
- [x] Docker/Ollama E2E 若因本地 daemon 不可用而无法执行，交付记录明确说明环境限制，不将其误报为代码回归。

## Answer

系统现在只保留 schema v7 / formula v6 的统计与报表契约。旧 Trial alias、重复 Decode
summary scalar、独立 Comparison 模块、旧 CSV 布局、Comparison metric/statistic/lower selector、
focus Run 和 steady fallback 配置均已删除；CLI、ADR、Metric Catalog、报表和导出文档同步到
当前五窗口 metric-point 合同。投影回读和应用级测试使用 canonical `offered`，不恢复持久化
`total` alias。

Trial HTML 与 Comparison HTML 使用真实导出在 1440x1000 和 390x844 视口完成浏览器验收。
Trial 的三个筛选器、统计/operational 折叠和清空恢复通过；Comparison 可分别筛选 Point
Summary 与 Trial Statistics。所有宽表只在自身容器滚动，body 无横向 overflow、无文本重叠
或空白主表。QA 发现并修复了 metadata 自动 table layout 被长 identity 撑宽导致的移动端
1px overflow；验收生成的数据库、HTML 和截图不纳入交付。

最终验证：`uv lock --check`、Ruff、compileall、`git diff --check` 均通过；非 Docker E2E
测试 `1048 passed`。按任务权限边界未启动 Docker/Ollama E2E，也未把未执行项误报为代码
回归或通过结果。
