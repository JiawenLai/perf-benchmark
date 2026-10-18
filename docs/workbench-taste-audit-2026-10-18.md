# Workbench：taste-skill 安装与界面审查

日期：2026-10-18。结论：技能已更新并使用；当前界面有值得改进的可用性问题，优先处理加载状态、操作字号与点击区域、分析位置恢复，以及手机首屏的信息分配。本轮只做审查，没有修改界面实现。

后续已按这些优先项实施，见[界面改进与验证记录](workbench-ui-improvements-validation-2026-10-18.md)。以下保留改进前的审查事实。

## 技能安装

- 来源：[Leonxlnx/taste-skill](https://github.com/Leonxlnx/taste-skill)，安装默认主技能 `skills/taste-skill`，名称 `design-taste-frontend`。
- 版本：上游 v2，固定到提交 [`f624f37a8c650b9cc550253104925efe4c8de246`](https://github.com/Leonxlnx/taste-skill/tree/f624f37a8c650b9cc550253104925efe4c8de246/skills/taste-skill)。
- 安装位置：本机 Codex 技能目录下的 `taste-skill`。使用 Codex 自带 skill-installer 安装；29 个文件逐一与该提交的 Git blob 哈希一致，无缺失或额外文件。
- 原有单文件实验版已备份到本机 Codex 备份目录，未保留在启用技能目录中。
- 下一轮对话会自动识别新版；本轮已直接读取新版 `SKILL.md`、审查规范，并运行其官方检查脚本。

## 适用边界与检查范围

[新版技能说明](https://github.com/Leonxlnx/taste-skill/blob/f624f37a8c650b9cc550253104925efe4c8de246/skills/taste-skill/SKILL.md) 明确写着 “Not for dashboards or app screens.”。Workbench 属于数据密集型应用，因此使用它的真实浏览器测量、截图复核、层级与可读性方法；不把营销页的图片数量、动画数量、巨大标题或全面取消边框要求转成产品需求，也不套用 Awwwards 分数。

设计理解：面向性能测试人员的分析工作台，核心任务是辨认当前负载、结果与异常，并继续定位到轮次和请求。应保留准确的数据口径、暗色工作区、轮次区分和现有光轨效果。

已检查：

- 当前工作台结果页：`http://127.0.0.1:8091/#/runs/run-b2f02f75b0e9?panel=results`。
- 官方浏览器检查：1440×900、768×1024、390×844；六张首屏/页面拼图全部人工复核。
- 完整结果页的真实交互：进入“指标统计 → Token 数量”，再刷新；观察首次加载与数据返回后的状态。
- 相关源码与样式：页面状态、导航、加载判断、统计矩阵和响应布局。

独立审查浏览器与临时页面均已关闭；原有用户页面保持原位置。没有运行新的推理压测、修改数据或加入新的动画。

## 优先改进项

### 1. 首次加载不要显示成无数据或不可用

**已在浏览器复现，并由源码确认。** 完整结果页首次进入和刷新时，短暂出现“不可用”“尚未保存轮次结果”；请求完成后，同一任务正常显示 12 个成功请求和两个轮次。

原因：完整结果页在请求尚未完成时，把未返回的 `trials` 转为 `[]`，结果组件据空数组显示无数据；任务状态的 `undefined` 同样被显示为“不可用”。这里的 `Suspense` 只覆盖组件懒加载，不覆盖数据请求等待。

建议明确区分“正在读取”“读取成功但无记录”“读取失败”。后台刷新已有数据时继续显示原结果，并单独呈现刷新状态，避免闪回空页面。无需新增接口或修改正式结果语义。

依据：[Run.tsx:449](../frontend/src/pages/Run.tsx#L449)、[Run.tsx:500](../frontend/src/pages/Run.tsx#L500)、[ResultDashboard.tsx:433](../frontend/src/ResultDashboard.tsx#L433)。

### 2. 提高常用操作的可读性和点击面积

**已由实际浏览器测量确认。** 当前三种宽度的顶部导航均为 10px 字号、每项 60×23.5px；“刷新”按钮为 10px 字号，桌面/平板 40×25px，手机 34×25px。官方检查在桌面/平板发现 23 个低于 13px 的文本块，在手机发现 22 个。

建议先调整导航、切换任务、刷新、筛选标签等操作界面，形成清晰的正文、辅助说明、数据三层字号。可将常用标签提高到约 12–14px，手机主要控件提供约 40–44px 的点击高度；表格数值和图表仍按信息密度分别处理，不统一膨胀整页。

这些尺寸是设计建议，不是完整无障碍认证结论。[WCAG 的目标尺寸规则](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html) 还包含间距与例外条件，不能只根据按钮高度判定是否合规。现有辅助文字按 CSS 纯色计算约为 6.1–6.5:1，没有证据支持先重做整套配色；实际更突出的问题是字号和操作尺寸。

依据：[run-desk.css:72](../frontend/src/run-desk.css#L72)、[run-desk.css:251](../frontend/src/run-desk.css#L251)、[浏览器实测](</tmp/perf-taste-audit-20261018/results/supplemental-measurements.json>)。源码中单条声明会被后续样式覆盖，本文采用最终计算值。

### 3. 刷新和分享链接时保留当前分析位置

**已在浏览器复现，并由源码确认。** 在完整结果页选择“指标统计 → Token 数量”，地址仍是 `/results?panel=results`；刷新后回到“图表总览”。

`resultSection` 与 `metricGroup` 只保存在组件状态中。建议沿用现有 URL 参数机制保存当前结果视图和指标分组，让刷新、返回与复制链接都能恢复当前分析位置。默认值仍保持现状；复用现有路由即可，不需要增加状态管理库。

依据：[Run.tsx:116](../frontend/src/pages/Run.tsx#L116)、[Run.tsx:129](../frontend/src/pages/Run.tsx#L129)、[Run.tsx:286](../frontend/src/pages/Run.tsx#L286)、[Run.tsx:300](../frontend/src/pages/Run.tsx#L300)。

### 4. 调整手机首屏的信息分配

**已由截图和浏览器测量确认。** 390×844 视口中，首张主图卡从 y=427.953px 开始，高 406.984px。前半屏是导航、任务摘要、主舞台状态和两行筛选；“高亮轮次”标签与右侧选择框的距离也较远。

建议把当前统计窗口、主图和选中轮次合为紧凑的设置摘要，保留常用入口，将次要设置放在可展开的筛选区。增大点击面积时，同时减少重复元信息和分散行，避免把图表继续向下挤。

页面底部的推理服务、GPU、工具自身在本次任务中均显示“未配置采集”，手机上仍各占一个完整面板。可在三者都未配置时提供一行或一个紧凑状态区，保留各自的入口与明确状态；有数据或不同错误状态时继续分别呈现，不能合并成一个模糊的“没有监控”。

证据：[手机首屏](/tmp/perf-taste-audit-20261018/results/mobile-fold.jpg)、[手机完整页面拼图](/tmp/perf-taste-audit-20261018/results/mobile-page-01.jpg)。没有发现横向溢出；这里属于信息组织优化。

## 后续两项小改进

以下已有源码证据，但本轮未完成对应的窄屏横滚或键盘行为复测，优先级低于上述已复现项。

| 候选 | 依据与建议 | 实施后的验证 |
| --- | --- | --- |
| 矩阵横滚时固定统计值首列 | 手机表格最小宽度 480px、首列约 90px，而行头是 `position: static`；查看右侧指标可能移走 Mean、P99 等行名。保留横滚并固定首列。[results.css:186](../frontend/src/results.css#L186)、[results.css:394](../frontend/src/results.css#L394) | 390px 横滚到最右侧，检查行名、数值和说明弹层仍清楚可用。 |
| 统一主舞台标签页的键盘行为 | “压测现场／测试结果”有 `tablist/tab` 语义，但缺少结果详情页已有的方向键、单一 Tab 焦点和面板关联。复用现有模式。[Run.tsx:518](../frontend/src/pages/Run.tsx#L518)，对照 [Run.tsx:234](../frontend/src/pages/Run.tsx#L234) | 按 [WAI-ARIA Tabs 模式](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) 检查方向键、Tab、选中状态和焦点可见性。 |

## 官方检查结果如何解释

| 检查 | 原始结果 | 本次解释 |
| --- | --- | --- |
| `lint.mjs frontend/src` | 39 文件，74 FAIL、37 WARN | 多数是营销页规则匹配，不能当作 111 个产品缺陷。 |
| `inspect.mjs` 三种宽度 | 合并 8 FAIL、2 WARN | 未通过该技能的营销页门槛；按实际应用场景逐项判断。 |
| 横向溢出 | 三种宽度均为 0 | 当前页面没有整页横向溢出。 |
| 浏览器控制台错误 | 三种宽度均为 0 | 本次所检查页面加载无控制台错误。 |
| 截图 | 3 张首屏、3 张页面拼图 | 全部已复核；没有把自动计数替代视觉判断。 |

可采纳的发现是小字、重复微型标签、首屏层级和操作区域。`BENCH DESK`、`01 PERFORMANCE` 等低优先级装饰可适当减弱，但真实指标名称、轮次身份与来源必须保留。

不直接采纳的规则：

- 少于四张照片、没有视频：分析工作台应优先显示真实图表，不为凑数量加入照片。
- 全面禁止等宽字体、细线和边框：数值对齐、真实表格、图表区域有其用途；仅考虑减少重复嵌套边框。
- 动画数量门槛：不为营销页评分增加持续动画，继续遵守[已测量的动画 CPU 边界](workbench-animation-cpu-validation-2026-10-18.md)。
- “首屏没有按钮”：脚本只将较大的 CTA 计入该项，实际存在刷新和其他操作，不能照字面报告成没有按钮。
- “静止元素阴影”：样本来自默认关闭的任务菜单子树，截图未显示该浮层，不能判作可见装饰缺陷。

## 截图审视记录

```text
ROUND 1
Seen in one second: 暗色性能分析台，两组绿色/紫色负载结果。
Idea (one sentence): 把正式轮次结果、负载与延迟放在同一分析工作区。
Live thing: 切换图表、统计窗口和高亮轮次，继续打开请求或完整结果。
Layout words by section: 任务=横条 / 主图=大面板 / 吞吐与请求=分栏 / 监控=三栏。
Scores: design N/A · usability N/A · creativity N/A · content N/A → overall N/A
Caps applied: 技能明确排除仪表盘，不用营销页评分衡量该产品。
Top three problems (most visible first), each with the screenshot it shows in and the fix:
1. mobile-fold.jpg：首屏前半段被任务和筛选分散占据；压紧元信息，归拢筛选。
2. desktop-fold.jpg / mobile-fold.jpg：导航与操作小字、点击区域偏小；提高常用操作字号和命中面积。
3. mobile-page-01.jpg：三个未配置监控面板重复占空间；统一提供紧凑入口，保留各自状态。
```

加载状态和链接恢复问题来自单独的真实交互复核，没有冒充截图可以证明的发现。本轮为评审，未进行改版、抽取随机视觉方向或迭代修改。

## 建议实施顺序与证据

先处理加载状态与分析位置恢复；再统一常用操作尺寸并整理手机筛选区域；随后补齐矩阵首列与标签页键盘行为。保持正式统计口径、图表数据、轮次颜色及现有动画参数。实施时分别验证首次加载/空结果/失败、刷新与链接恢复、390/768/1440px 布局和键盘行为。

原始证据保留在本机，不加入 Git：

- [官方检查报告](/tmp/perf-taste-audit-20261018/results/report.json)、[源码规则报告](/tmp/perf-taste-audit-20261018/results/lint-report.json)、[精确尺寸补测](/tmp/perf-taste-audit-20261018/results/supplemental-measurements.json)。
- [桌面首屏](/tmp/perf-taste-audit-20261018/results/desktop-fold.jpg)、[平板首屏](/tmp/perf-taste-audit-20261018/results/tablet-fold.jpg)、[手机首屏](/tmp/perf-taste-audit-20261018/results/mobile-fold.jpg)。
- [自动审查与人工分类摘要](/tmp/perf-taste-audit-20261018/results/audit-summary.md)。

这些 `/tmp` 文件受系统临时目录生命周期约束。该审查阶段没有修改应用源码，也尚未提交；之前未提交的 CPU 优化及其他工作区改动保持原样。
