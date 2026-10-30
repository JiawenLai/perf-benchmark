# AI 推理性能测试平台首页

平台默认入口为 `#/dashboard`，使用 React、Tailwind CSS 4 和 Framer Motion。首页、测试中心、启动、结果与对比统一采用 Hallmark Cobalt 主题。

## 设计与交互

- 浅色技术界面、钴蓝强调色、石墨色图表预览，自托管 Familjen Grotesk 与 IBM Plex Sans 字体。
- 首屏仅保留功能说明、操作入口及混合流动的名词。名称和术语直接融入 ASCII 背景，不显示类别标签、知识区、额外跳转或静态推理示例。
- 流水线图展示正式八个 Stage 的职责顺序，使用桌面横排。图下注明实际执行由 Scheduler 驱动 Executor，指标与结果增量处理。平台仅提供桌面布局，最小宽度 1200px，窄窗口横向滚动；不提供移动端菜单和布局。
- 页脚直接链接到文档站，不再展示 FAQ 或重复启动测试区。
- 背景可以暂停、继续，暂停时保留当前位置；离开视口或页面隐藏时停止动画，系统减少动态效果时保持静态。名词仅作领域示例，不是支持清单或性能验收结论。
- 图表复用现有 Plotly。可切换吞吐量、首字延迟、端到端延迟与三种负载场景，并暂停或继续演示。每两秒更新一次；页面不可见或图表离开视口时停止更新。
- 所有图表与数值均明确标注为合成演示数据，不读取正式结果、不创建 Run、不发送模型请求。正式结果继续由原有结果读取路径提供。
- 支持 390、768、1440 像素布局、原生移动导航对话框、键盘焦点、跳到主要内容及图表数据表。减少动态效果时默认暂停演示。
- 概览页面独立懒加载。Tailwind 使用 `lp:` 前缀、关闭全局 Preflight。全站颜色和字体由 `styles.css` 的根主题提供，字体在应用入口加载，直接打开内页也保持一致。首页仅保留局部石墨色演示区域；正式图表使用适配浅色背景的坐标轴、提示框和系列配色。图表根据容器实际尺寸调整，正式数据沿用原有读取路径。

## 文件与本地运行

页面代码位于 `frontend/src/platform/`：`homepage.config.json` 是首页内容的唯一配置，包含标题、说明、按钮、名词、Stage 流水线、文档入口与页脚；编辑方式见 [首页内容配置](homepage-content.md)。`PlatformPage.tsx` 负责结构，`StagePipeline.tsx` 展示阶段图，`InferenceField.tsx` 负责字符与名词流动，`cobalt-home.css` 定义首页样式。`DemoDashboard.tsx` 和 `demo-data.ts` 提供合成图表；`PlatformHeader.tsx` 和 `platform.css` 提供共享导航。

```bash
cd frontend
npm ci
npm run dev
```

打开开发服务器输出的地址，默认进入 `#/dashboard`。实际启动测试、查看结果等功能需要正常运行平台后端；开发服务器将 `/api` 转发到 `127.0.0.1:8088`。生产构建执行 `npm run build`，仍输出到现有工作台静态资源目录。

## 验证

`frontend/tests/browser/platform-dashboard.spec.ts` 覆盖三种屏幕宽度、配置文案和名词列表、实际画布动画与暂停稳定性、默认路由、图表切换、暂停数据稳定性、移动导航关闭与焦点恢复、CTA、减少动态效果和键盘访问，确认首页不调用 `/api`。容器缩放由 `platform-recovery.spec.ts` 覆盖。

本轮实现范围、来源与验证记录见 [Cobalt 首页交付记录](cobalt-homepage-2026-10-29.md)。
