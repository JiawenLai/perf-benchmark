# 首页内容配置

只需编辑 [homepage.config.json](../frontend/src/platform/homepage.config.json)。它是首页文案与背景名词的唯一内容来源，不需要改 React 组件。

| 配置项 | 可修改内容 |
| --- | --- |
| `pageTitle` | 浏览器标题 |
| `hero.titleLines` | 主标题，每项显示一行 |
| `hero.description` | 功能说明 |
| `hero.primaryAction` / `secondaryAction` | 按钮文字与已有页面路径 |
| `terms` | 混合流动的所有名词，直接添加、删除或修改字符串 |
| `workflow` | 流水线标题、说明与运行关系注释 |
| `workflow.stages` | 八个 Stage 的名称和职责说明；顺序与项目契约一致 |
| `preview.note` | 图表示例说明 |
| `documentation` | 文档入口文字与站点地址 |
| `footer` | 页脚文字和链接 |

`terms` 是一个平铺列表，没有分类字段。示例：

```json
"terms": ["Qwen3-8B", "vLLM", "H100", "prefill", "LongBench", "KV cache"]
```

名称会与字符背景一起连续流动，自动测量文字宽度并留出间距。暂停后保留位置，继续时接着移动；减少动态效果时保持静态。列表为空时只保留字符背景。名称用于界面装饰，不代表已经支持、部署或测试过对应项目。

配置使用标准 JSON，字符串使用双引号，最后一项后不加逗号。共享导航、图表指标名称、单位和正式结果不属于文案配置；修改背景名称不会修改测试参数或结果。

## 修改后生效

开发模式 `npm run dev` 下，保存配置后自动更新。当前 8088 / 8097 服务使用构建后的页面；修改配置后，在项目的 `frontend` 目录运行：

```bash
npm run build
```

然后刷新 [Cobalt 首页](http://127.0.0.1:8097/#/dashboard)，无需重启后端。

## 当前调整

只保留 Cobalt 和混合名词流。删除分类标签、知识区、首屏次级跳转、静态 input/prefill/decode 示例、领域说明、FAQ 与底部重复启动按钮，同时删除相应配置项和样式。

“测试流水线”按正式契约展示 `loader → normalization → selector → executor → scheduler → metrics → saver → exporter`。桌面横排，平板沿箭头连续折行，手机纵向排列。它展示插件职责顺序，实际执行由 Scheduler 驱动 Executor，指标与结果增量处理。此说明与正式执行的生命周期展示分别承担不同职责，不将八个 Stage 解释为串行物化。

使用文档直接链接到用户指定的 [文档站](https://perf-benchmark-docs.peachyslug2.chatgpt.site)。自动请求该站返回 403，因此这里只确认页面链接地址与打开方式，不声称已验证站点内容可访问。

本轮构建、310 项前端单元测试、10 项相关浏览器检查、格式检查、`git diff --check` 和 `uv lock --check` 通过。浏览器检查覆盖实际画布变化与暂停稳定性、配置文案与名词、八阶段顺序与空间连线顺序、已删除内容、文档链接、首屏单个主操作、三种宽度、减少动态效果、图表交互与缩放、移动菜单、键盘和路由。

Hallmark 独立视觉复核结论为 `ship`。证据：[桌面全页](../.hallmark/cobalt-stages-2026-10-29/desktop.png)、[手机全页](../.hallmark/cobalt-stages-2026-10-29/mobile.png)。此轮首页精简未修改后端测量路径，也未将合成演示作为真实模型性能验收。

专用模拟服务的状态切换和快捷入口默认收在“演示菜单”中；正式服务不显示此菜单，也不接入模拟数据。发布与 Docker 构建沿用已有前端构建流程，无需额外的首页服务。

最终合入范围、上游同步与完整验证结果见 [Workbench 合入记录](workbench-integration-2026-10-29.md)。
